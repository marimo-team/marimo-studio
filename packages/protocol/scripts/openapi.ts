import * as Host from "@marimo-team/host-protocol/Host";
import { OpenApi } from "effect/http-api";
/** Print the OpenAPI document of the host protocol as JSON. `--experimental` adds Studio's operations. */
import { parseArgs } from "node:util";

import * as Studio from "../src/Studio.ts";

const { values } = parseArgs({ options: { experimental: { type: "boolean", default: false } } });
const options = { referencePolicy: Host.referencePolicy };
const document = values.experimental
  ? OpenApi.fromApi(Studio.Api, options)
  : OpenApi.fromApi(Host.Api, options);

process.stdout.write(`${JSON.stringify(document, null, 2)}\n`);
