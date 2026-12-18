import { documentationServerArguments } from "./server-arguments.ts";

const serverArguments = documentationServerArguments(process.argv.slice(2), process.env.PORT);

process.argv.splice(2, process.argv.length, ...serverArguments);
const cli = import.meta.resolve("vitepress/dist/node/cli.js");
await import(cli);
