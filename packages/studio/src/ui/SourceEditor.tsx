import type { Extension, StateEffect } from "@codemirror/state";
import type { ViewUpdate } from "@uiw/react-codemirror";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";

import {
  Annotation,
  Compartment,
  EditorSelection,
  EditorState,
  Transaction,
} from "@codemirror/state";
import { EditorView, getDefaultExtensions } from "@uiw/react-codemirror";
import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { loadSourceLanguage, plainTextSourceLanguage } from "./languages.ts";
import { useStudioTheme } from "./theme.tsx";

export interface SourceEditorHandle {
  focus(): void;
  requestMeasure(): void;
  /** Put the cursor at a 1-based line and column, scroll it into view, and focus. */
  reveal(line: number, column: number): void;
}

interface SourceEditorProps {
  active: boolean;
  documentId: string;
  incarnation: number;
  label: string;
  language: string;
  readOnly: boolean;
  replacementVersion: number;
  value: string;
  onChange: (value: string) => void;
  onSave: () => void;
}

interface StoredEditorState {
  replacementVersion: number;
  state: EditorState;
  scrollTop: number;
  scrollLeft: number;
}

interface EditorCompartments {
  access: Compartment;
  attributes: Compartment;
  language: Compartment;
  theme: Compartment;
}

const externalChange = Annotation.define<boolean>();

const sourceLineSeparator = (value: string): string | undefined => {
  const separators = value.match(/\r\n|\r|\n/g);
  const first = separators?.[0];
  return first !== undefined && separators?.every((separator) => separator === first) === true
    ? first
    : undefined;
};

// The line separator follows the text, so a replacement can change it.
const separator = new Compartment();

const separatorExtension = (value: string): Extension => {
  const lineSeparator = sourceLineSeparator(value);
  return lineSeparator === undefined ? [] : EditorState.lineSeparator.of(lineSeparator);
};

const sourceEditorState = (value: string, extensions: ReadonlyArray<Extension>): EditorState =>
  EditorState.create({
    doc: value,
    extensions: [...extensions, separator.of(separatorExtension(value))],
  });

const basicSetup = {
  autocompletion: true,
  bracketMatching: true,
  closeBrackets: true,
  foldGutter: true,
  highlightActiveLine: true,
  highlightActiveLineGutter: true,
  highlightSelectionMatches: true,
  history: true,
  lineNumbers: true,
  searchKeymap: true,
} as const;

const synchronizeValue = (view: EditorView, value: string): void => {
  if (view.state.sliceDoc() === value) {
    return;
  }
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert: value },
    annotations: [externalChange.of(true), Transaction.addToHistory.of(false)],
  });
};

const editorStateKey = (documentId: string, incarnation: number): string =>
  `${documentId}\u0000${incarnation}`;

/**
 * Replace the text with a version from disk by changing only the range that
 * differs, outside the editor's undo history. The history maps the author's
 * own edits through the change, so undo takes back their edits and keeps the
 * other writer's.
 */
const replaceText = (view: EditorView, value: string): void => {
  if (view.state.facet(EditorState.lineSeparator) !== sourceLineSeparator(value)) {
    view.dispatch({ effects: separator.reconfigure(separatorExtension(value)) });
  }
  // Offsets count each line break once, as the editor's do.
  const next = view.state.toText(value);
  const before = view.state.doc.toString();
  const after = next.toString();
  const shorter = Math.min(before.length, after.length);
  let start = 0;
  while (start < shorter && before[start] === after[start]) {
    start += 1;
  }
  let end = 0;
  while (
    end < shorter - start &&
    before[before.length - 1 - end] === after[after.length - 1 - end]
  ) {
    end += 1;
  }
  view.dispatch({
    changes: {
      from: start,
      to: before.length - end,
      insert: next.slice(start, after.length - end),
    },
    annotations: [externalChange.of(true), Transaction.addToHistory.of(false)],
  });
};

export const SourceEditor = forwardRef<SourceEditorHandle, SourceEditorProps>(function SourceEditor(
  {
    active,
    documentId,
    incarnation,
    label,
    language,
    readOnly,
    replacementVersion,
    value,
    onChange,
    onSave,
  },
  forwardedRef,
) {
  const container = useRef<HTMLDivElement | null>(null);
  const editor = useRef<EditorView | null>(null);
  const states = useRef(new Map<string, StoredEditorState>());
  const incarnations = useRef(new Map<string, string>());
  const [compartments] = useState<EditorCompartments>(() => ({
    access: new Compartment(),
    attributes: new Compartment(),
    language: new Compartment(),
    theme: new Compartment(),
  }));
  const [initialStateKey] = useState(() => editorStateKey(documentId, incarnation));
  const currentDocument = useRef(initialStateKey);
  const scrollFrame = useRef<number | undefined>(undefined);
  const onChangeRef = useRef(onChange);
  const theme = useStudioTheme();
  const [loadedLanguage, setLoadedLanguage] = useState<{
    id: string;
    extension: Extension;
  }>({ id: "", extension: plainTextSourceLanguage() });
  const languageExtension =
    loadedLanguage.id === language ? loadedLanguage.extension : plainTextSourceLanguage();
  const updateListener = useMemo(
    () =>
      EditorView.updateListener.of((update: ViewUpdate) => {
        const document = currentDocument.current;
        const stored = states.current.get(document);
        states.current.set(document, {
          replacementVersion: stored?.replacementVersion ?? 0,
          state: update.state,
          scrollTop: stored?.scrollTop ?? 0,
          scrollLeft: stored?.scrollLeft ?? 0,
        });
        if (
          update.docChanged &&
          !update.transactions.some((transaction) => transaction.annotation(externalChange))
        ) {
          onChangeRef.current(update.state.sliceDoc());
        }
      }),
    [],
  );
  const baseExtensions = useMemo(
    () => [
      updateListener,
      ...getDefaultExtensions({
        basicSetup,
        theme: "none",
      }),
    ],
    [updateListener],
  );
  const accessExtensions = useMemo(
    () => [EditorView.editable.of(!readOnly), EditorState.readOnly.of(readOnly)],
    [readOnly],
  );
  const attributeExtension = useMemo(
    () =>
      EditorView.contentAttributes.of({
        "aria-label": label,
        "aria-readonly": String(readOnly),
        tabindex: "0",
      }),
    [label, readOnly],
  );
  const themeExtensions = useMemo(
    () =>
      getDefaultExtensions({
        basicSetup: false,
        indentWithTab: false,
        theme,
      }),
    [theme],
  );
  const extensions = useMemo(
    () => [
      ...baseExtensions,
      compartments.access.of(accessExtensions),
      compartments.attributes.of(attributeExtension),
      compartments.language.of(languageExtension),
      compartments.theme.of(themeExtensions),
    ],
    [
      accessExtensions,
      attributeExtension,
      baseExtensions,
      compartments,
      languageExtension,
      themeExtensions,
    ],
  );
  const [initialEditor] = useState(() => ({
    documentId,
    extensions,
    replacementVersion,
    value,
  }));
  useEffect(() => {
    let current = true;
    void loadSourceLanguage(language).then((extension) => {
      if (current) {
        setLoadedLanguage({ id: language, extension });
      }
    });
    return () => {
      current = false;
    };
  }, [language]);

  useLayoutEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  useLayoutEffect(() => {
    const parent = container.current;
    if (!parent) {
      return;
    }
    const state = sourceEditorState(initialEditor.value, initialEditor.extensions);
    const view = new EditorView({ parent, state });
    editor.current = view;
    const key = currentDocument.current;
    incarnations.current.set(initialEditor.documentId, key);
    states.current.set(key, {
      replacementVersion: initialEditor.replacementVersion,
      state,
      scrollTop: 0,
      scrollLeft: 0,
    });
    return () => {
      if (scrollFrame.current !== undefined) {
        globalThis.cancelAnimationFrame(scrollFrame.current);
      }
      view.destroy();
      editor.current = null;
    };
  }, [initialEditor]);

  useLayoutEffect(() => {
    const view = editor.current;
    if (!view) {
      return;
    }
    const key = editorStateKey(documentId, incarnation);
    const previousIncarnation = incarnations.current.get(documentId);
    if (previousIncarnation !== undefined && previousIncarnation !== key) {
      states.current.delete(previousIncarnation);
    }
    incarnations.current.set(documentId, key);
    let restored: StoredEditorState | undefined;
    if (currentDocument.current !== key) {
      if (scrollFrame.current !== undefined) {
        globalThis.cancelAnimationFrame(scrollFrame.current);
        scrollFrame.current = undefined;
      }
      const outgoing = currentDocument.current;
      const outgoingState = states.current.get(outgoing);
      states.current.set(outgoing, {
        replacementVersion: outgoingState?.replacementVersion ?? 0,
        state: view.state,
        scrollTop: view.scrollDOM.scrollTop,
        scrollLeft: view.scrollDOM.scrollLeft,
      });
      restored = states.current.get(key);
      currentDocument.current = key;
      view.setState(restored?.state ?? sourceEditorState(value, extensions));
    }
    const effects: Array<StateEffect<unknown>> = [];
    for (const [compartment, extension] of [
      [compartments.access, accessExtensions],
      [compartments.attributes, attributeExtension],
      [compartments.language, languageExtension],
      [compartments.theme, themeExtensions],
    ] as const) {
      if (compartment.get(view.state) !== extension) {
        effects.push(compartment.reconfigure(extension));
      }
    }
    if (effects.length > 0) {
      view.dispatch({ effects });
    }
    const previous = states.current.get(key);
    const authoritativeReplacement =
      previous !== undefined &&
      previous.replacementVersion !== replacementVersion &&
      view.state.sliceDoc() !== value;
    const preservedScroll = {
      top: restored?.scrollTop ?? view.scrollDOM.scrollTop,
      left: restored?.scrollLeft ?? view.scrollDOM.scrollLeft,
    };
    if (authoritativeReplacement) {
      replaceText(view, value);
    } else {
      synchronizeValue(view, value);
    }
    states.current.set(key, {
      replacementVersion,
      state: view.state,
      scrollTop: preservedScroll.top,
      scrollLeft: preservedScroll.left,
    });
    if (restored || authoritativeReplacement) {
      const restoreScroll = () => {
        view.scrollDOM.scrollTop = preservedScroll.top;
        view.scrollDOM.scrollLeft = preservedScroll.left;
      };
      restoreScroll();
      if (scrollFrame.current !== undefined) {
        globalThis.cancelAnimationFrame(scrollFrame.current);
      }
      scrollFrame.current = globalThis.requestAnimationFrame(() => {
        restoreScroll();
        scrollFrame.current = undefined;
      });
    }
  }, [
    accessExtensions,
    attributeExtension,
    compartments,
    documentId,
    extensions,
    incarnation,
    languageExtension,
    replacementVersion,
    themeExtensions,
    value,
  ]);

  useImperativeHandle(
    forwardedRef,
    () => ({
      focus: () => editor.current?.focus(),
      requestMeasure: () => editor.current?.requestMeasure(),
      reveal: (line, column) => {
        const view = editor.current;
        if (!view) {
          return;
        }
        const { doc } = view.state;
        const target = doc.line(Math.min(Math.max(line, 1), doc.lines));
        const position = target.from + Math.min(Math.max(column - 1, 0), target.length);
        view.dispatch({
          selection: EditorSelection.cursor(position),
          effects: EditorView.scrollIntoView(position, { y: "center" }),
        });
        view.focus();
      },
    }),
    [],
  );

  useEffect(() => {
    if (active) {
      editor.current?.requestMeasure();
    }
  }, [active, documentId]);

  const save = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!readOnly && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      onSave();
    }
  };

  return <div ref={container} className="studio-source-editor-root" onKeyDownCapture={save} />;
});
