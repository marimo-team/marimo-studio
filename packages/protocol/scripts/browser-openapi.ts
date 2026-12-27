/** Print the OpenAPI document of Studio's browser host configuration as JSON. */
import * as Host from "@marimo-team/host-protocol/Host";
import { OpenApi } from "effect/http-api";

import * as Browser from "../src/Browser.ts";

const document = OpenApi.fromApi(Browser.Api, { referencePolicy: Host.referencePolicy });

process.stdout.write(`${JSON.stringify(document, null, 2)}\n`);
