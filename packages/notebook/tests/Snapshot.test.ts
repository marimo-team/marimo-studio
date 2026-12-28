import * as Snapshot from "@marimo-studio/hosts/Snapshot";
import { Context, Deferred, Effect, Layer, Queue, Stream } from "effect";
import { HttpClient } from "effect/http";

import type { ValueReply } from "../src/testing/Contract.ts";

import * as Notebook from "../src/Notebook.ts";
import { contract, notebook, Upstream } from "../src/testing/Contract.ts";

// The suite writes the notebook stream after the page opens it and answers
// each read after the page sends it, so this source hands the snapshot host
// each recorded part when the suite gives it.
const recorded = Layer.effectContext(
  Effect.gen(function* () {
    const connections = yield* Queue.unbounded<string | null>();
    const stream = yield* Deferred.make<ReadonlyArray<Snapshot.Event>>();
    const reads = yield* Queue.unbounded<{
      readonly read: Snapshot.Read;
      readonly reply: (reply: ValueReply) => void;
    }>();
    const media = new Map<string, Snapshot.Media>();
    const handle = (reply: Extract<ValueReply, { readonly kind: "bytes" }>) => {
      const mediaId = `m-${media.size + 1}`;
      media.set(mediaId, { mimetype: reply.mimetype, bytes: reply.bytes });
      return {
        kind: "handle",
        media_id: mediaId,
        mimetype: reply.mimetype,
        size: reply.size ?? reply.bytes.byteLength,
      };
    };
    const answer = (reply: ValueReply): Snapshot.Answer => {
      if (reply.kind === "reject") {
        const { type, title, status, detail } = reply.problem;
        const problem = { type, title, status };
        return {
          kind: "problem",
          problem: detail === undefined ? problem : { ...problem, detail },
        };
      }
      const value = reply.kind === "media" ? { kind: "media", media: reply.media } : handle(reply);
      return {
        kind: "value",
        value: { variable_id: "v1", revision: reply.revision, accepted: reply.accepted, value },
      };
    };
    const source: Snapshot.Source = {
      catalog: Effect.succeed([
        { event: "notebook", data: { notebook } },
        { event: "ready", id: "catalog-1", data: {} },
      ]),
      notebook: Stream.fromEffect(
        Effect.andThen(Queue.offer(connections, null), Deferred.await(stream)),
      ),
      read: (read) =>
        Effect.callback((resume) => {
          Queue.offerUnsafe(reads, {
            read,
            reply: (reply) => resume(Effect.succeed(answer(reply))),
          });
        }),
      media: (mediaId) => Effect.sync(() => media.get(mediaId)),
      widgets: Effect.succeed(null),
      send: () => Effect.succeed(null),
      controls: Effect.succeed(new Map()),
    };
    const unsupported = Effect.die(new Error("A recording carries no live events or commands."));
    return Context.make(HttpClient.HttpClient, yield* Snapshot.make(source)).pipe(
      Context.add(Upstream, {
        connected: Queue.take(connections),
        send: (...events) => Deferred.succeed(stream, events).pipe(Effect.asVoid),
        drop: unsupported,
        answer: () => unsupported,
        read: (reply) =>
          Effect.map(Queue.take(reads), ({ read, reply: give }) => {
            give(reply);
            return { name: read.name, accept: read.accept?.join(",") };
          }),
      }),
    );
  }),
);

const ends = "A recording ends at ready, so no event follows its snapshot.";
const reads = "A recording lists only reads in operations, so the page refuses every command.";

contract(
  "Notebook.layer over the snapshot host",
  Notebook.layer.pipe(Layer.provideMerge(recorded)),
  {
    except: {
      "replaces a record with the one that has its id": ends,
      "deletes removed records and an execution's items with it": ends,
      "surfaces a rejection and sends new work with a new key": reads,
      "retries an uncertain command with the same key": reads,
    },
  },
);
