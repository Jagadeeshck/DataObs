# Third-party software notices

DataObs is proprietary software of KJC InfoTech Limited (see `LICENSE`). It depends on
the third-party components below, each under its own license. Their licenses are not
changed by the DataObs license. Generated 2026-12-15 from the runtime
`requirements.txt` closure and the Console production dependencies; regenerate on dependency changes.

## Notes

- **psycopg / psycopg-binary (LGPL-3.0)**: installed as separate libraries and not modified or statically linked, so users can replace them.
- **certifi, pathspec (MPL-2.0)**: unmodified.
- **@elastic/eui, @elastic/charts, @elastic/eui-theme-***: offered by Elastic under SSPL-1.0 or the Elastic License 2.0. DataObs uses them under the Elastic License 2.0. Elasticsearch and Kibana are separate products run under the Elastic license that applies to the deployment.

## Python runtime (54)

| Package | Version | License |
|---|---|---|
| APScheduler | 3.11.3 | MIT License |
| PyJWT | 2.15.1 | MIT |
| PyYAML | 6.0.3 | MIT License |
| SQLAlchemy | 2.1.6 | MIT |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| boto3 | 1.43.123 | Apache-2.0 |
| botocore | 1.43.123 | Apache-2.0 |
| certifi | 2026.10.23 | Mozilla Public License 2.0 (MPL 2.0) |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| confluent-kafka | 2.16.1 | Apache Software License |
| elastic-transport | 9.4.2 | Apache Software License |
| elasticsearch | 9.5.1 | Apache-2.0 |
| fastapi | 0.162.0 | MIT |
| googleapis-common-protos | 1.76.0 | Apache-2.0 |
| grpcio | 1.85.1 | Apache-2.0 |
| h11 | 0.16.0 | MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.28.1 | BSD License |
| idna | 3.20 | BSD-3-Clause |
| jmespath | 1.1.0 | MIT License |
| jsonschema | 4.25.1 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| opentelemetry-exporter-otlp-common | 0.66b2 | Apache-2.0 |
| opentelemetry-exporter-otlp-proto-common | 1.45.2 | Apache-2.0 |
| opentelemetry-exporter-otlp-proto-grpc | 1.45.2 | Apache-2.0 |
| opentelemetry-instrumentation | 0.66b2 | Apache-2.0 |
| opentelemetry-proto | 1.45.2 | Apache-2.0 |
| opentelemetry-sdk | 1.45.2 | Apache-2.0 |
| opentelemetry-semantic-conventions | 0.66b2 | Apache-2.0 |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| protobuf | 7.36.2 | 3-Clause BSD License |
| pydantic | 2.14.2 | MIT |
| pydantic_core | 2.50.2 | MIT |
| python-dateutil | 2.9.0.post0 | BSD License; Apache Software License |
| referencing | 0.37.0 | MIT |
| requests | 2.34.2 | Apache Software License |
| rpds-py | 2026.9.1 | MIT |
| s3transfer | 0.19.3 | Apache Software License |
| six | 1.17.0 | MIT License |
| sniffio | 1.3.1 | MIT License; Apache Software License |
| starlette | 1.10.0 | BSD-3-Clause |
| tenacity | 9.2.1 | Apache-2.0 |
| typing-inspection | 0.4.4 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| tzlocal | 5.4.5 | MIT |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |
| wrapt | 2.5.2 | BSD-2-Clause |

## Console production dependencies (273)

| Package | Version | License |
|---|---|---|
| @babel/code-frame | 7.29.7 | MIT |
| @babel/generator | 7.29.12 | MIT |
| @babel/helper-globals | 7.29.7 | MIT |
| @babel/helper-module-imports | 7.29.7 | MIT |
| @babel/helper-string-parser | 7.29.11 | MIT |
| @babel/helper-validator-identifier | 7.29.7 | MIT |
| @babel/parser | 7.29.12 | MIT |
| @babel/runtime | 7.29.10 | MIT |
| @babel/template | 7.29.7 | MIT |
| @babel/traverse | 7.29.12 | MIT |
| @babel/types | 7.29.11 | MIT |
| @base2/pretty-print-object | 1.0.1 | BSD-2-Clause |
| @elastic/charts | 71.5.1 | Elastic License 2.0 (elected; dual SSPL-1.0 / ELv2) |
| @elastic/datemath | 5.0.3 | Apache-2.0 |
| @elastic/eui | 117.0.0 | Elastic License 2.0 (elected; dual SSPL-1.0 / ELv2) |
| @elastic/eui-theme-borealis | 8.0.0 | Elastic License 2.0 (elected; dual SSPL-1.0 / ELv2) |
| @elastic/eui-theme-common | 10.0.0 | Elastic License 2.0 (elected; dual SSPL-1.0 / ELv2) |
| @elastic/prismjs-esql | 1.1.4 | MIT |
| @emotion/babel-plugin | 11.13.5 | MIT |
| @emotion/cache | 11.14.0 | MIT |
| @emotion/css | 11.13.5 | MIT |
| @emotion/hash | 0.9.2 | MIT |
| @emotion/memoize | 0.9.0 | MIT |
| @emotion/react | 11.14.0 | MIT |
| @emotion/serialize | 1.3.3 | MIT |
| @emotion/sheet | 1.4.0 | MIT |
| @emotion/unitless | 0.10.0 | MIT |
| @emotion/use-insertion-effect-with-fallbacks | 1.2.0 | MIT |
| @emotion/utils | 1.4.2 | MIT |
| @emotion/weak-memoize | 0.4.0 | MIT |
| @hello-pangea/dnd | 16.6.0 | Apache-2.0 |
| @jridgewell/gen-mapping | 0.3.13 | MIT |
| @jridgewell/resolve-uri | 3.1.2 | MIT |
| @jridgewell/sourcemap-codec | 1.6.0 | MIT |
| @jridgewell/trace-mapping | 0.3.31 | MIT |
| @mapbox/hast-util-table-cell-style | 0.2.1 | BSD-2-Clause |
| @opentelemetry/api | 1.10.0 | Apache-2.0 |
| @opentelemetry/api-logs | 0.221.0 | Apache-2.0 |
| @opentelemetry/context-zone-peer-dep | 2.12.0 | Apache-2.0 |
| @opentelemetry/core | 2.10.0 | Apache-2.0 |
| @opentelemetry/core | 2.12.0 | Apache-2.0 |
| @opentelemetry/exporter-trace-otlp-http | 0.221.0 | Apache-2.0 |
| @opentelemetry/instrumentation | 0.221.0 | Apache-2.0 |
| @opentelemetry/instrumentation-document-load | 0.66.0 | Apache-2.0 |
| @opentelemetry/instrumentation-fetch | 0.221.0 | Apache-2.0 |
| @opentelemetry/otlp-exporter-base | 0.221.0 | Apache-2.0 |
| @opentelemetry/otlp-transformer | 0.221.0 | Apache-2.0 |
| @opentelemetry/resources | 2.10.0 | Apache-2.0 |
| @opentelemetry/resources | 2.12.0 | Apache-2.0 |
| @opentelemetry/sdk-logs | 0.221.0 | Apache-2.0 |
| @opentelemetry/sdk-metrics | 2.10.0 | Apache-2.0 |
| @opentelemetry/sdk-trace | 2.10.0 | Apache-2.0 |
| @opentelemetry/sdk-trace | 2.12.0 | Apache-2.0 |
| @opentelemetry/sdk-trace-base | 2.10.0 | Apache-2.0 |
| @opentelemetry/sdk-trace-base | 2.12.0 | Apache-2.0 |
| @opentelemetry/sdk-trace-web | 2.10.0 | Apache-2.0 |
| @opentelemetry/sdk-trace-web | 2.12.0 | Apache-2.0 |
| @opentelemetry/semantic-conventions | 1.44.0 | Apache-2.0 |
| @popperjs/core | 2.11.8 | MIT |
| @reduxjs/toolkit | 1.9.7 | MIT |
| @remix-run/route-pattern | 0.22.1 | MIT |
| @tanstack/query-core | 5.90.20 | MIT |
| @tanstack/react-query | 5.90.20 | MIT |
| @types/hast | 2.3.10 | MIT |
| @types/hoist-non-react-statics | 3.3.7 | MIT |
| @types/lodash | 4.17.27 | MIT |
| @types/mdast | 3.0.15 | MIT |
| @types/numeral | 2.0.5 | MIT |
| @types/parse-json | 4.0.2 | MIT |
| @types/parse5 | 5.0.3 | MIT |
| @types/prismjs | 1.26.6 | MIT |
| @types/prop-types | 15.7.15 | MIT |
| @types/react | 18.3.28 | MIT |
| @types/react-dom | 18.3.7 | MIT |
| @types/react-window | 1.8.8 | MIT |
| @types/refractor | 3.4.1 | MIT |
| @types/unist | 2.0.11 | MIT |
| @types/use-sync-external-store | 0.0.3 | MIT |
| aria-hidden | 1.2.6 | MIT |
| attr-accept | 2.2.5 | MIT |
| babel-plugin-macros | 3.1.0 | MIT |
| bail | 1.0.5 | MIT |
| bezier-easing | 2.1.0 | MIT |
| callsites | 3.1.0 | MIT |
| ccount | 1.1.0 | MIT |
| character-entities | 1.2.4 | MIT |
| character-entities-html4 | 1.1.4 | MIT |
| character-entities-legacy | 1.1.4 | MIT |
| character-reference-invalid | 1.1.4 | MIT |
| chroma-js | 2.6.0 | (BSD-3-Clause AND Apache-2.0) |
| cjs-module-lexer | 2.3.0 | MIT |
| classnames | 2.5.1 | MIT |
| collapse-white-space | 1.0.6 | MIT |
| comma-separated-tokens | 1.0.8 | MIT |
| convert-source-map | 1.9.0 | MIT |
| cookie-es | 3.1.1 | MIT |
| cosmiconfig | 7.1.0 | MIT |
| css-box-model | 1.2.1 | MIT |
| csstype | 3.2.3 | MIT |
| cytoscape | 3.33.1 | MIT |
| d3-array | 1.2.4 | BSD-3-Clause |
| d3-array | 2.12.1 | BSD-3-Clause |
| d3-cloud | 1.2.9 | BSD-3-Clause |
| d3-collection | 1.0.7 | BSD-3-Clause |
| d3-color | 3.1.0 | ISC |
| d3-dispatch | 1.0.6 | BSD-3-Clause |
| d3-format | 2.0.0 | BSD-3-Clause |
| d3-interpolate | 2.0.1 | BSD-3-Clause |
| d3-interpolate | 3.0.1 | ISC |
| d3-path | 2.0.0 | BSD-3-Clause |
| d3-scale | 3.3.0 | BSD-3-Clause |
| d3-shape | 2.1.0 | BSD-3-Clause |
| d3-time | 2.1.1 | BSD-3-Clause |
| d3-time-format | 3.0.0 | BSD-3-Clause |
| debug | 4.4.3 | MIT |
| detect-node-es | 1.1.0 | MIT |
| emoticon | 3.2.0 | MIT |
| error-ex | 1.3.4 | MIT |
| es-errors | 1.3.0 | MIT |
| es-module-lexer | 3.0.4 | MIT |
| escape-string-regexp | 4.0.0 | MIT |
| extend | 3.0.2 | MIT |
| file-selector | 0.4.0 | MIT |
| find-root | 1.1.0 | MIT |
| focus-lock | 1.3.6 | MIT |
| function-bind | 1.1.2 | MIT |
| get-nonce | 1.0.1 | MIT |
| hasown | 2.0.4 | MIT |
| hast-to-hyperscript | 9.0.1 | MIT |
| hast-util-from-parse5 | 6.0.1 | MIT |
| hast-util-is-element | 1.1.0 | MIT |
| hast-util-parse-selector | 2.2.5 | MIT |
| hast-util-raw | 6.1.0 | MIT |
| hast-util-to-html | 7.1.3 | MIT |
| hast-util-to-parse5 | 6.0.0 | MIT |
| hast-util-whitespace | 1.0.4 | MIT |
| hastscript | 6.0.0 | MIT |
| hoist-non-react-statics | 3.3.2 | BSD-3-Clause |
| html-void-elements | 1.0.5 | MIT |
| immer | 9.0.21 | MIT |
| import-fresh | 3.3.1 | MIT |
| import-in-the-middle | 3.5.3 | Apache-2.0 |
| inherits | 2.0.4 | ISC |
| inline-style-parser | 0.1.1 | MIT |
| internmap | 1.0.1 | ISC |
| is-alphabetical | 1.0.4 | MIT |
| is-alphanumerical | 1.0.4 | MIT |
| is-arrayish | 0.2.1 | MIT |
| is-buffer | 2.0.5 | MIT |
| is-core-module | 2.17.0 | MIT |
| is-decimal | 1.0.4 | MIT |
| is-hexadecimal | 1.0.4 | MIT |
| is-plain-obj | 2.1.0 | MIT |
| is-plain-object | 5.0.0 | MIT |
| is-whitespace-character | 1.0.4 | MIT |
| is-word-character | 1.0.4 | MIT |
| js-tokens | 4.0.0 | MIT |
| jsesc | 3.1.0 | MIT |
| json-parse-even-better-errors | 2.3.1 | MIT |
| jwt-decode | 4.0.0 | MIT |
| lines-and-columns | 1.2.4 | MIT |
| lodash | 4.18.1 | MIT |
| loose-envify | 1.4.0 | MIT |
| luxon | 1.28.1 | MIT |
| markdown-escapes | 1.0.4 | MIT |
| mdast-util-definitions | 4.0.0 | MIT |
| mdast-util-to-hast | 10.2.0 | MIT |
| mdurl | 1.0.1 | MIT |
| memoize-one | 5.2.1 | MIT |
| memoize-one | 6.0.0 | MIT |
| module-details-from-path | 1.0.4 | MIT |
| moment | 2.31.0 | MIT |
| moment-timezone | 0.5.48 | MIT |
| ms | 2.1.3 | MIT |
| node-emoji | 1.11.0 | MIT |
| numeral | 2.0.6 | MIT |
| object-assign | 4.1.1 | MIT |
| oidc-client-ts | 3.3.0 | Apache-2.0 |
| parent-module | 1.0.1 | MIT |
| parse-entities | 2.0.0 | MIT |
| parse-json | 5.2.0 | MIT |
| parse5 | 6.0.1 | MIT |
| path-parse | 1.0.7 | MIT |
| path-type | 4.0.0 | MIT |
| picocolors | 1.1.1 | ISC |
| prismjs | 1.30.0 | MIT |
| prop-types | 15.8.1 | MIT |
| property-information | 5.6.0 | MIT |
| querystringify | 2.2.0 | MIT |
| raf-schd | 4.0.3 | MIT |
| re-reselect | 4.0.1 | MIT |
| react | 18.3.1 | MIT |
| react-clientside-effect | 1.2.8 | MIT |
| react-dom | 18.3.1 | MIT |
| react-dropzone | 11.7.1 | MIT |
| react-element-to-jsx-string | 15.0.0 | MIT |
| react-focus-lock | 2.13.7 | MIT |
| react-focus-on | 3.10.2 | MIT |
| react-is | 16.13.1 | MIT |
| react-is | 17.0.2 | MIT |
| react-is | 18.1.0 | MIT |
| react-is | 18.3.1 | MIT |
| react-redux | 8.1.3 | MIT |
| react-remove-scroll | 2.7.2 | MIT |
| react-remove-scroll-bar | 2.3.8 | MIT |
| react-router | 8.5.1 | MIT |
| react-router-dom | 7.18.1 | MIT |
| react-style-singleton | 2.2.3 | MIT |
| react-virtualized-auto-sizer | 1.0.26 | MIT |
| react-window | 1.8.11 | MIT |
| redux | 4.2.1 | MIT |
| redux-thunk | 2.4.2 | MIT |
| refractor | 3.6.0 | MIT |
| rehype-raw | 5.1.0 | MIT |
| rehype-react | 6.2.1 | MIT |
| rehype-stringify | 8.0.0 | MIT |
| remark-breaks | 2.0.2 | MIT |
| remark-emoji | 2.2.0 | MIT |
| remark-parse-no-trim | 8.0.4 | MIT |
| remark-rehype | 8.1.0 | MIT |
| repeat-string | 1.6.1 | MIT |
| require-in-the-middle | 8.0.1 | MIT |
| requires-port | 1.0.0 | MIT |
| reselect | 4.1.8 | MIT |
| resolve | 1.22.13 | MIT |
| resolve-from | 4.0.0 | MIT |
| scheduler | 0.23.2 | MIT |
| source-map | 0.5.7 | BSD-3-Clause |
| space-separated-tokens | 1.1.5 | MIT |
| state-toggle | 1.0.3 | MIT |
| stringify-entities | 3.1.0 | MIT |
| style-to-object | 0.3.0 | MIT |
| stylis | 4.2.0 | MIT |
| supports-color | 10.2.2 | MIT |
| supports-preserve-symlinks-flag | 1.0.0 | MIT |
| tabbable | 5.3.3 | MIT |
| text-diff | 1.0.1 | Apache-2.0 |
| tiny-invariant | 1.3.3 | MIT |
| trim-trailing-lines | 1.1.4 | MIT |
| trough | 1.0.5 | MIT |
| ts-debounce | 4.0.0 | MIT |
| tslib | 1.14.1 | 0BSD |
| tslib | 2.9.1 | 0BSD |
| typescript | 5.9.3 | Apache-2.0 |
| unherit | 1.1.3 | MIT |
| unified | 9.2.2 | MIT |
| unist-builder | 2.0.3 | MIT |
| unist-util-generated | 1.1.6 | MIT |
| unist-util-is | 3.0.0 | MIT |
| unist-util-is | 4.1.0 | MIT |
| unist-util-position | 3.1.0 | MIT |
| unist-util-remove-position | 2.0.1 | MIT |
| unist-util-stringify-position | 2.0.3 | MIT |
| unist-util-visit | 1.4.1 | MIT |
| unist-util-visit | 2.0.3 | MIT |
| unist-util-visit-parents | 2.1.2 | MIT |
| unist-util-visit-parents | 3.1.1 | MIT |
| url-parse | 1.5.10 | MIT |
| use-callback-ref | 1.3.3 | MIT |
| use-memo-one | 1.1.3 | MIT |
| use-sidecar | 1.1.3 | MIT |
| use-sync-external-store | 1.7.0 | MIT |
| utility-types | 3.11.0 | MIT |
| uuid | 14.0.3 | MIT |
| vfile | 4.2.1 | MIT |
| vfile-location | 3.2.0 | MIT |
| vfile-message | 2.0.4 | MIT |
| web-namespaces | 1.1.4 | MIT |
| web-vitals | 6.2.3 | Apache-2.0 |
| xtend | 4.0.2 | MIT |
| yaml | 1.10.3 | ISC |
| zone.js | 0.16.3 | MIT |
| zwitch | 1.0.5 | MIT |
