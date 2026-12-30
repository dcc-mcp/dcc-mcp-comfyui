# Changelog

## [0.1.10](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.9...v0.1.10) (2026-12-29)


### Features

* **workflow:** add graph authoring, workspace library, and provenance lock ([cf75515](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/cf75515818a7ea448469a8cf5299598957b8d505))
* **workflow:** add graph authoring, workspace library, and provenance lock ([ef8c581](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/ef8c5813de1dbde0eb1572f8c09a0e9de80cf41f))


### Bug Fixes

* **workflow:** fail closed on incomplete provenance lock manifests ([64af788](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/64af788a69f9e42888224fc317b8ddb856011553))
* **workflow:** harden lock verification, rollback, and CI tool counts ([4055663](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/4055663f5d05a4511d0c3f36aa9f2e4e9a035306))
* **workflow:** preserve offline locks, runtime drift checks, and rollback safety ([d116073](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/d1160736e837f59c3a853aaad1734ce83f6b2759))
* **workflow:** read backups without following symlinks and lock verify reads ([d413704](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/d413704e54be2d8e7889ba4a4413761120cd9c8d))
* **workflow:** support read-only verify locks and nonblocking backup opens ([f4087d5](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/f4087d53c7258974a80d98dbc398502eac03b46f))


### Documentation

* refresh the generated DCC Buddy host matrix pointer ([584fc61](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/584fc618f7531b671f73a2406fd1e3462cfa5c6b))
* refresh the generated DCC Buddy host matrix pointer ([66940f8](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/66940f8de9c49ee0354d214edd09fc87f724e305))

## [0.1.9](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.8...v0.1.9) (2026-12-24)


### Features

* **install:** complete agent-first Install SOP v1 conformance ([25d85dc](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/25d85dcb29a5ce2a149b556a6a74b0f3b0a62b9b))
* **install:** complete agent-first Install SOP v1 conformance ([5d4e44a](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/5d4e44a351dd759d6a0f08593c0261c73f057fb6))
* **workflow:** add read-only workflow dependency and model preflight audit ([8a69989](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/8a69989e0fca11c11aabde9ce5219e44f63742e1))
* **workflow:** add read-only workflow dependency and model preflight audit ([444c91c](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/444c91c3763cf2610d92cbffeb0e8d4d0e3f4edc))


### Bug Fixes

* **ci:** migrate vx setup pins to vx-org v0.9.40 ([b1a41df](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/b1a41df9c14bf5f05f080eae441be14994991557))
* **ci:** trigger macOS opt-in on label and restore workflow contract lint ([8ca95ee](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/8ca95ee2d41b4cdfff9f4c91b6b5f58b9862685f))
* **install:** make doctor recovery steps executable ([deeaa22](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/deeaa22c7eb4f193a54b559153aa385fa6d6bbf6))
* **workflow:** resolve review findings for dependency audit ([c1cf33d](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/c1cf33dc1c4afd48fc4f93db1e23f501306e6727))

## [0.1.8](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.7...v0.1.8) (2026-12-12)


### Features

* refresh DCC Buddy branding for ComfyUI ([a44d3fc](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/a44d3fcb06afc5368f5f1563adddce1b37cd4c3d))
* refresh DCC Buddy branding for ComfyUI ([46b87b4](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/46b87b4f221bb3165171ae7d3730b4ef5eeb191b))


### Documentation

* retain the compatible ComfyUI skill identifier ([0797bd8](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/0797bd887ff7aa123163999fc69202fa76db39a6))

## [0.1.7](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.6...v0.1.7) (2026-12-05)


### Bug Fixes

* require DCC-MCP Core 0.22.2 ([b7197ae](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/b7197aea49ae129d3b7273d4a8bac6c6a820c550))
* require dcc-mcp-core 0.22.2 for the shared registry ([#41](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/41)) ([4161d26](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/4161d264016b9c14a625ce1359914bbbb481bc0c))


### Documentation

* clarify DCC-MCP brand and MIT attribution ([#35](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/35)) ([5531eae](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/5531eaedceb0400fbf9b7e074ccabdf18c6a6de8))
* correct CLI install and verification commands ([e2e7852](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/e2e7852107a532bb954b9eeb444adb1f33fccbeb))
* refresh the generated DCC-MCP host matrix pointer ([1ac986e](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/1ac986e8e3487489c9c6fb28d87829d29c814e98))
* refresh the generated DCC-MCP host matrix pointer ([b0818f7](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/b0818f7cd31cc90c626caeed9f40d0f84c0411fb))
* refresh the generated DCC-MCP host matrix pointer ([#37](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/37)) ([9792e46](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/9792e46689b01efa2f8bc0c30829a2f070c9d3bc))
* standardize CLI setup and raise Core baseline ([eea2943](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/eea29433a2062fba0866e5a1edcf26306664c036))
* standardize CLI setup path ([a2b5866](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/a2b58661657d9aa48938db91d43a9029f15cbdc2))

## [0.1.6](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.5...v0.1.6) (2026-10-17)


### Bug Fixes

* **ci:** keep uv.lock in sync with release-please version bumps ([#28](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/28)) ([2d57e04](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/2d57e041469d953d29052ccc4cccf0a71cba12d1))


### Documentation

* **readme:** add the generated DCC-MCP host matrix pointer ([c7b6814](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/c7b6814ec85a77a86e8e2c58e147cef839af1997))
* refresh the generated DCC-MCP host matrix pointer ([8b4e679](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/8b4e6797b8a61bfb04c47a4f07bc9f06341ffcde))

## [0.1.5](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.4...v0.1.5) (2026-09-10)


### Features

* add guided local game asset recipes ([b59d797](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/b59d79762d620f7f0926b6f0fec357ad1b174cb1))
* decouple official ComfyUI readiness ([#22](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/22)) ([ff722d8](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/ff722d8a0a17258cbf91a30630bc008f06fcfb7e))


### Bug Fixes

* verify quantized image roundtrips ([94ccac8](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/94ccac8265257e74ef8c964be61fcc2bce33d3cd))


### Documentation

* add canonical agent quickstart ([#24](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/24)) ([d80f651](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/d80f651d7f62bf29318c3b4be4c00e1c58ae14fd))
* add reproducible wooden crate example ([#23](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/23)) ([4cb7aaf](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/4cb7aafeb853515aef49d2f217c6bae33fe6c63e))
* clarify local game asset setup and authorization ([7792d05](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/7792d05317b5f1a465c125ddf9f22434a1dcf77e))

## [0.1.4](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.3...v0.1.4) (2026-08-26)


### Bug Fixes

* validate release artifact expiration ([a21996a](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/a21996aab51b7452056e0c4186f5c2e8b3ff5a13))

## [0.1.3](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.2...v0.1.3) (2026-08-26)


### Bug Fixes

* derive CI adapter version from release metadata ([f9f7157](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/f9f7157babb9d6a25306c8d27c7b29a12c6e7a67))
* preserve release artifact extraction ([e04a061](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/e04a06167f85a51d0a88adc860098b407d06b621))
* reject ambiguous release yaml ([5b231f4](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/5b231f41b3b611e40a0f02630ff8c48f63eb11f6))
* restrict release boolean spellings ([8fd1ce7](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/8fd1ce7ff798644899f68cc05d588c0accbdf8b5))
* use yaml 1.2 release booleans ([674ecee](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/674ecee93adaf7a71e2ee443bd7f1226ab9c9858))

## [0.1.2](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.1...v0.1.2) (2026-08-25)


### Features

* add ComfyUI install lifecycle ([cce93fe](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/cce93fe14eaf27ae7a9e28e65bb8b608dee7558b))
* add interactive 3d asset sync ([25aa3b7](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/25aa3b7d5d66847807379e73d753da0cf6128491))


### Bug Fixes

* reject cross-platform absolute asset paths ([9a0aedb](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/9a0aedbcbf0bae928f0b90511ed36bffbdcd22f1))

## [0.1.1](https://github.com/dcc-mcp/dcc-mcp-comfyui/compare/v0.1.0...v0.1.1) (2026-08-13)


### Features

* add production ComfyUI capabilities ([#4](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/4)) ([2134de5](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/2134de55b5f65c708807ea0159a8a72796499637))


### Bug Fixes

* synchronize bundled skill versions ([#6](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/6)) ([ff022ea](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/ff022ea85f5022d4564876180c2592161e91a557))

## 0.1.0 (2026-08-12)


### Features

* initial ComfyUI adapter MVP ([9f9627b](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/9f9627b1e92272406f2eba788ce850d1e3aafa9d))
* ship production-ready ComfyUI workflows ([#2](https://github.com/dcc-mcp/dcc-mcp-comfyui/issues/2)) ([ddb03cd](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/ddb03cd835db1f92b251a80e1d21307525a2e8fa))


### Bug Fixes

* accept ComfyUI API-format workflows ([93c8c4d](https://github.com/dcc-mcp/dcc-mcp-comfyui/commit/93c8c4da92b5ea3f3fb940f2f081446b979e59d2))

## Changelog

All notable changes are generated from Conventional Commits by Release Please.
