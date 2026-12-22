import { spawn } from "node:child_process";
import { once } from "node:events";
import { describe, expect, it } from "vite-plus/test";

import { signalProcessGroup } from "../scripts/process-group.ts";

// Windows has no process groups to signal.
describe.skipIf(process.platform === "win32")("signalProcessGroup", () => {
  it("ends a running group", async () => {
    const child = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], {
      detached: true,
    });
    await once(child, "spawn");

    signalProcessGroup(child.pid!, "SIGKILL");

    expect(await once(child, "exit")).toEqual([null, "SIGKILL"]);
  });

  it("accepts a group that ended before the signal", async () => {
    const child = spawn(process.execPath, ["-e", ""], { detached: true });
    await once(child, "exit");

    expect(() => signalProcessGroup(child.pid!, "SIGINT")).not.toThrow();
  });
});
