/** Print the OpenAPI document of Studio's workspace API as JSON. */
import * as Host from "@marimo-team/host-protocol/Host";
import { OpenApi } from "effect/http-api";

import * as Workspace from "../src/Workspace.ts";

const document = OpenApi.fromApi(Workspace.Api, { referencePolicy: Host.referencePolicy });

process.stdout.write(`${JSON.stringify(document, null, 2)}\n`);
