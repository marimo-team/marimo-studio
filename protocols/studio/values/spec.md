# Declared values

A **value read** returns a value the client's view declares, by name, without
running code the client supplies. A notebook can compute values that no cell
displays, such as a dataframe a chart reads. A view declares the values its
page may read, and the page reads each one by its name.

    ValueAnswer   { variable_id, revision, accepted, value }
    ValueContent  ValueMedia { kind: "media", media, metadata }
                | ValueHandle { kind: "handle", media_id, mimetype, size, metadata }
    MediaMetadata { width, height }

The value is **embedded** when the response carries it as `Media`, and
**referenced** when the response carries a **handle** to bytes the client
fetches from the [media route](#media-handles). Hosts MAY reference any
value and SHOULD reference values that have no text encoding or are too large
to embed.

The [Effect module](../../../packages/protocol/src/experimental/Values.ts)
defines the message formats. The [examples](fixtures/) show complete messages.

## Names

A view declares a value in its `view.toml`, or by showing a selector in one of
its page's hosts:

```toml
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

```html
<span mo-value="summary.total"></span>
```

`order-counts` reads the variable `orders`, applies `count_by_region` from
`transforms.py` in the view's directory, and represents the result with the
view's rules. `summary.total` reads `summary` at the
[RFC 6901](https://www.rfc-editor.org/rfc/rfc6901) pointer `/total`.

A page element reads its target under a name of its own read types: a
`mo-value` element reads `summary.total`, an `<marimo-output>` element
`summary.total@display`, and one with `accept="image/png"`
`summary.total@image/png`. An element that shows a declared value reads
`order-counts@display` the same way.
[`cases/host-names.json`](conformance/cases/host-names.json) lists the rule's
cases. The host
resolves the name to the variable, pointer, transform, and rules. Clients
can request a media type and require a particular revision.

## Reading a value

```http
GET /notebooks/{notebook_id}/studio/values/order-counts?accept=application/json
Authorization: Bearer <token>
```

`name` is a path segment. A selector such as `report.rows[0]["a/b"]` is
percent-encoded in it, `/` included.

`accept` lists the media types the client can use, comma-separated and in order
of preference. `*/*` accepts the runtime's own rendering of the value, the one
a cell would display, at its place in the list. Without `accept`, the host
reads in the types the value declares. A value that lists `accept` in
`view.toml` answers only those types: the host keeps the requested types the
value lists, in the request's order, and answers `406 not-acceptable` with the
declared types in `available` when none remain. Entries match by equality, so
`*/*` matches only `*/*`. The host answers in the first type it can produce,
and `406 not-acceptable` when it can produce none of them.
Clients MUST check `mimetype` before interpreting the value.

To read the value seen on the notebook stream, send both fields of the
variable's `revision` as query parameters.

```http
GET /notebooks/{notebook_id}/studio/values/order-counts?execution_id=e12&update=0
Authorization: Bearer <token>
```

`execution_id` is a nonempty opaque string. Encode it as a query value.
`update` is a decimal integer between 0 and 9007199254740991, with no sign
or leading zeros. Send each parameter once. Omit both to read the current
value by name. A host MUST reject a mismatched revision with `409 conflict`
before returning content or issuing a media handle.

A value read as an accepted `application/json` MUST be the JSON text of the
value itself, converted by the view's rules ahead of the default rules, so a
client can parse it. The runtime's own rendering follows the runtime's display
conventions instead, which the runtime's output renderer understands.

## The response

```http
HTTP/1.1 200 OK
Content-Type: application/json

{ "variable_id": "v-orders",
  "revision": { "execution_id": "e12", "update": 0 },
  "accepted": "application/json",
  "value": { "kind": "media", "media": { "mimetype": "application/json", "data": "{\"north\": 2, \"south\": 1}" } } }
```

`variable_id` names the `variable` item the host read, and `revision` the value
it read. Clients compare `revision` with the `revision` of that `variable`
record for equality. A client following the stream MUST check the variable
ID and revision before using an answer or fetching media. If either has
changed, discard the answer and read at the new revision.

`accepted` is the entry of the read's accept list that produced the value: the
concrete media type for data, or `*/*` for the runtime's own rendering. A
recording of the view keeps the same answer under the same name.

A large value comes back as a handle:

```http
HTTP/1.1 200 OK
Content-Type: application/json

{ "variable_id": "v-sales",
  "revision": { "execution_id": "e14", "update": 0 },
  "accepted": "application/vnd.apache.arrow.stream",
  "value": { "kind": "handle", "media_id": "m-7f3a",
             "mimetype": "application/vnd.apache.arrow.stream", "size": 20971520 } }
```

The client then fetches the bytes from
`/notebooks/{notebook_id}/studio/media/m-7f3a` while the revision is current.

## Display size

`metadata` gives the size to display an image at, as `width` and `height` in
CSS pixels, the way marimo's mimebundle metadata does. Hosts MAY send it with
embedded media and with a handle, and SHOULD send it for an image whose pixels
differ from its display size, such as a PNG of a matplotlib figure drawn with
twice the pixels for high-density screens. Clients that show the image SHOULD
display it at that size, and at its natural size when the host omits
`metadata`.

## Authorization and effects

`studio.value.read` is an operation of its own. Hosts MUST list it in
`operations` only for clients they permit to read values, and MUST authorize
it independently of `runtime.execute`, so a client can read values without
permission to run code. A host answers `501 unsupported-operation` when it
does not offer the operation, and `403 forbidden` when the client may not read
values or the client's view does not declare the name. A variable's name alone
is a value only when the view declares it.

A value read is a `GET` and takes no `Idempotency-Key`. It changes no record
the host publishes, and hosts MUST NOT publish events on any stream for it.
Reading a value runs the transform and rules the view declares, and code the
value's type defines, such as a property getter a pointer selects. That code
can have effects of its own.

## Problems

| Condition                                                                                 | Response                    |
| ----------------------------------------------------------------------------------------- | --------------------------- |
| `accept` is not a list of media types                                                     | `400 invalid-request`       |
| A revision field is missing, malformed, or repeated                                       | `400 invalid-request`       |
| The view's transform or rules do not load                                                 | `400 invalid-request`       |
| The client may not read values, or its view does not declare the name                     | `403 forbidden`             |
| The notebook binds no variable the name reads, or its pointer selects nothing             | `404 not-found`             |
| The request asks for none of the types a value that lists `accept` answers in             | `406 not-acceptable`        |
| The value has no representation in any accepted type                                      | `406 not-acceptable`        |
| The notebook has no runtime holding the value, or its runtime has ended                   | `409 no-runtime`            |
| The revision differs from the request or changes during the read                          | `409 conflict`              |
| The transform, the rules, or the value's representation gave other bytes for one revision | `409 nondeterministic`      |
| Every accepted representation exceeds the read limit                                      | `413 too-large`             |
| The transform, a rule, or the value's own code raised, or the read's run failed           | `500 read-failed`           |
| The host does not offer `studio.value.read`                                               | `501 unsupported-operation` |

`not-acceptable` carries `available`, the types the value answers in. When
the value has no representation, the problem also names the item that has
none: `path`, its RFC 6901 pointer into the transformed value, `value_type`,
its type, `accept`, the types the read asked for, and `fix`, the rule or
transform that converts it. `detail` repeats them as prose. `too-large`
carries the same members, and `available` lists the types the value has
beyond the limit.

Studio assigns `urn:marimo-studio:problem:<name>` to `not-acceptable`,
`nondeterministic`, `too-large`, and `read-failed`. The remaining types use
marimo's `urn:marimo:problem:<name>` namespace. Live and exported pages receive
the same problem types. The conditions match the read problem table in
[marimo-export's recording specification](https://github.com/marimo-team/marimo-export/blob/main/protocols/recording/README.md#read-problems).
[`conformance/cases/read-problems.json`](conformance/cases/read-problems.json)
lists the problem each read program failure answers.

A host that retains a value after its runtime ends MAY answer from it. Values
retained that way keep the revision they were read at, so a client still
compares revisions to tell whether they are current.

## Media handles

A handle's `media_id` is opaque. Send it back to the media route as received.
The [media problem fixtures](fixtures/media/problems/) show the error responses.

### Fetching the bytes

```http
GET /notebooks/{notebook_id}/studio/media/{media_id}
Authorization: Bearer <token>

HTTP/1.1 200 OK
Content-Type: application/vnd.apache.arrow.stream
Content-Length: 20971520

<20971520 bytes>
```

The host MUST answer with exactly the bytes the handle describes, with the
handle's `mimetype` as `Content-Type` and `size` bytes in the body. A client
SHOULD treat a body of another length as a failed fetch. The body is not JSON
and carries no envelope. Problems are `application/problem+json` as on every
other route.

### Lifetime

A handle belongs to the variable revision it was read from. Hosts MUST serve
it while that revision is the variable's current revision, unless they drop it
earlier to stay within a limit on the bytes they hold, and MAY serve it longer.
After the variable is updated or removed, the runtime ends, or the host drops
the handle, the host answers `404 not-found`, and the client reads the value
again to receive a new handle. Fetching a handle does not extend its lifetime.
A client MAY fetch the same handle more than once.

### Authorization and effects

The media route has no operation name of its own and does not appear in
`operations`. A handle exists only for a client that was permitted
`studio.value.read` on the notebook, and hosts MUST authorize the route as
part of that operation: a client that may not read the notebook's values
receives `403 forbidden`, and a host that does not offer
`studio.value.read` receives `404 not-found` for every handle, because it
issues none.

A host MAY serve a handle only to the client whose read returned it, and
answers `404 not-found` to every other client.

Fetching bytes is a `GET`. It takes no `Idempotency-Key`, changes no record,
and publishes no events.

### Problems

| Condition                                                              | Response        |
| ---------------------------------------------------------------------- | --------------- |
| The handle is unknown or dropped, or its revision is no longer current | `404 not-found` |
| The client may not read this notebook's values                         | `403 forbidden` |
