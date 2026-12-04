#!/bin/bash
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
# Regenerate the TypeScript types from the API's OpenAPI schema.
#   scripts/gen_ts_client.sh        (needs catena[serve] and Node 18+)
set -euo pipefail
cd "$(dirname "$0")/.."
python -c 'import json; from catena.server.app import create_app; print(json.dumps(create_app().openapi(), indent=1))' \
  > clients/typescript/openapi.json
cd clients/typescript
npx --yes openapi-typescript@7 openapi.json -o src/schema.d.ts
