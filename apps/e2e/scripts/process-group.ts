import { spawnSync } from "node:child_process";

export const liveProcessGroupMembers = (processGroupId: number): Array<number> | undefined => {
  const result = spawnSync("ps", ["-axo", "pid=,pgid=,stat="], {
    encoding: "utf8",
    maxBuffer: 4 * 1024 * 1024,
  });
  if (result.error || result.status !== 0) {
    return undefined;
  }
  return result.stdout
    .split("\n")
    .map((line) => line.trim().split(/\s+/))
    .filter((fields) => fields.length >= 3)
    .map(([pid, group, state]) => ({
      group: Number(group),
      pid: Number(pid),
      state,
    }))
    .filter(
      ({ group, pid, state }) =>
        group === processGroupId && Number.isSafeInteger(pid) && pid > 0 && !state.startsWith("Z"),
    )
    .map(({ pid }) => pid)
    .sort((left, right) => left - right);
};

/** Signal every process of a group, which may have ended already. */
export const signalProcessGroup = (processGroupId: number, signal: NodeJS.Signals): void => {
  try {
    process.kill(-processGroupId, signal);
  } catch (cause) {
    if (!(cause instanceof Error && "code" in cause && cause.code === "ESRCH")) {
      throw cause;
    }
  }
};
