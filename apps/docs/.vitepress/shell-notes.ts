import type { MarkdownOptions } from "vitepress";

// Keep Markdown runnable. A comment after a continuation backslash breaks
// the command, so place the leading argument notes beside their lines here.
export const shellNotes: NonNullable<MarkdownOptions["codeTransformers"]>[number] = {
  name: "studio:shell-notes",
  code(code) {
    if (this.options.lang !== "sh" || !this.source.startsWith("# ")) {
      return;
    }

    const lines = this.source.split("\n");
    const start = lines.indexOf("");
    if (start < 1) {
      return;
    }
    const notes = new Map<string, string>();
    for (const line of lines.slice(0, start)) {
      const match = /^# (\S+) {2,}(.+)$/.exec(line);
      if (!match) {
        return;
      }
      notes.set(match[1], match[2]);
    }

    const rows = code.children.filter((child) => child.type === "element");
    for (const [index, row] of rows.entries()) {
      if (index <= start) {
        continue;
      }
      row.children = [{ type: "element", tagName: "span", properties: {}, children: row.children }];
      const key = lines[index].trim().split(/[=\s]+/)[0];
      const note = notes.get(key);
      if (!note) {
        continue;
      }
      notes.delete(key);
      row.children.push({
        type: "element",
        tagName: "span",
        properties: { class: "shell-note vp-copy-ignore" },
        children: [{ type: "text", value: "# " + note }],
      });
    }
    if (notes.size) {
      throw new Error("Unmatched shell notes: " + [...notes.keys()].join(", "));
    }
    code.children = code.children.slice(code.children.indexOf(rows[start + 1]));
    this.addClassToHast(code, "shell-command");
  },
};
