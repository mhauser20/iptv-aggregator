# Vendored files

Unmodified copies from npm, served by the app so the API docs and the web player work without internet.

| File | npm package | Path in package | License | SHA-256 |
|---|---|---|---|---|
| `swagger-ui/swagger-ui-bundle.js` | swagger-ui-dist 5.36.0 | `swagger-ui-bundle.js` | Apache-2.0 | `b164c5a22535e40dae08c00271674a67e437ec195098c55fcedf8ffac7ac3c88` |
| `swagger-ui/swagger-ui.css` | swagger-ui-dist 5.36.0 | `swagger-ui.css` | Apache-2.0 | `7eb9f5a125e4bc9b3f0b71869b66d1a3d7c501f972f53d44ef91c2ae6c5bda5e` |
| `redoc/redoc.standalone.js` | redoc 2.5.4 | `bundles/redoc.standalone.js` | MIT | `dcaf76612bc4a3fbcc923a8966dee2f6146a5f32e5ce1b6f02dd60cbbf89500b` |
| `hls/hls.light.min.js` | hls.js 1.7.5 | `dist/hls.light.min.js` | Apache-2.0 | `f7e2119b620b9e46b765e9fb85c4ef8a6295b07cf29b87907425103d76518a7f` |

To update: run `npm pack <package>@<version>`, copy the same files and
the license files over these, update this table, and run `pytest tests/test_api_docs.py`. Then open `/docs`
and `/redoc`, and play a channel on the Watch tab, with outside hosts blocked.

Stay on ReDoc 2.x: 3.4.2 does not load as a plain script and its bundle contains a telemetry address.
