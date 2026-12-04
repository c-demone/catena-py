# @c-demone/catena-client

TypeScript client for `catena serve`, the HTTP API of [catena](https://c-demone.github.io/catena-py/).
Used by catena-app and the catena VS Code extension. Apache-2.0.

```ts
import { Catena } from "@c-demone/catena-client";

// desktop: `catena serve` writes its address and token to ~/.catena/serve.json
const catena = new Catena({ url: "http://127.0.0.1:8765", token });

const { run, dag, timeline } = await catena.run("latest");
const stop = catena.watch(run.run_id, {
  state: ({ job, state }) => console.log(job, state),
  event: (e) => console.log(e.kind, e.data),
  end: ({ status }) => console.log("run", status),
});
```

`src/schema.d.ts` and `openapi.json` are generated from the server:
`scripts/gen_ts_client.sh` in the catena repository. CI fails when they are out of date.
