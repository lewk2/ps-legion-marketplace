# Changelog

## [0.42.0](https://github.com/lewk2/ps-legion-marketplace/compare/v0.41.0...v0.42.0) (2026-12-10)


### ⚠ BREAKING CHANGES

* Channel settings reject the retired greet key.
* **dispatch:** SSH hosts and workers must both speak exchange protocol 2 for the Claude quota reply.
* **limits:** SSH hosts and workers must both speak exchange protocol 2 for the Claude quota reply.
* **lifecycle:** Use legion update or legion uninstall [--purge] in place of install mode flags. Install and uninstall use all discovered targets.
* **python:** rename the CLI to legion and parse arguments with Click ([#45](https://github.com/lewk2/ps-legion-marketplace/issues/45))
* uninstall the previous plugin before installing legion@ps-legion-marketplace. No plugin migration is provided.

### Features

* **accounts:** launch accounts through legion without per-account shortcuts ([#110](https://github.com/lewk2/ps-legion-marketplace/issues/110)) ([3716e2d](https://github.com/lewk2/ps-legion-marketplace/commit/3716e2dd22e0cf01a74a41a7e7be1720f56d80c5))
* **accounts:** set up any account by its worker ([#208](https://github.com/lewk2/ps-legion-marketplace/issues/208)) ([4a3eac4](https://github.com/lewk2/ps-legion-marketplace/commit/4a3eac4c39530bb5705bb2c93cb3054a83f6e5e1))
* bake the process into legion ([#145](https://github.com/lewk2/ps-legion-marketplace/issues/145)) ([4780e1b](https://github.com/lewk2/ps-legion-marketplace/commit/4780e1b567ad81550fcc23fe71882f44fabea415))
* **bin:** one limits command for every tool ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **channels:** each channel is owned by one Guardian ([#173](https://github.com/lewk2/ps-legion-marketplace/issues/173)) ([120996e](https://github.com/lewk2/ps-legion-marketplace/commit/120996ef6153e3d63285e142e68f3a18037af805))
* **container:** container environments ([#215](https://github.com/lewk2/ps-legion-marketplace/issues/215)) ([0ebc356](https://github.com/lewk2/ps-legion-marketplace/commit/0ebc356cca6cb2df072ee1acd93f963495a36c98))
* dispatch members through one call and collect them with legion wait ([#183](https://github.com/lewk2/ps-legion-marketplace/issues/183)) ([b3d11c3](https://github.com/lewk2/ps-legion-marketplace/commit/b3d11c3f88e816fff087e8232138dfe8bafe7f1c))
* **dispatch:** Contained security level for members ([#193](https://github.com/lewk2/ps-legion-marketplace/issues/193)) ([76b6acd](https://github.com/lewk2/ps-legion-marketplace/commit/76b6acdbba51fd5039b67a7cb10f2de370055e9b))
* **dispatch:** let contained members use the project's own toolchain ([#197](https://github.com/lewk2/ps-legion-marketplace/issues/197)) ([9fbd723](https://github.com/lewk2/ps-legion-marketplace/commit/9fbd723fe64e70dd32c493f56e533ec12b350413))
* **dispatch:** one run lifecycle for every mode ([#206](https://github.com/lewk2/ps-legion-marketplace/issues/206)) ([2da31c1](https://github.com/lewk2/ps-legion-marketplace/commit/2da31c1f0cbe4f09dc0fee4c4d0c3cf9657194a4))
* **dispatch:** run members on a remote worker over SSH ([#204](https://github.com/lewk2/ps-legion-marketplace/issues/204)) ([5d31b68](https://github.com/lewk2/ps-legion-marketplace/commit/5d31b6855500185c4df6c54ba83be6770082cd47))
* **dispatch:** send attachments with the brief ([#198](https://github.com/lewk2/ps-legion-marketplace/issues/198)) ([2e23904](https://github.com/lewk2/ps-legion-marketplace/commit/2e2390499619cc930e27bfdf07518efbe78223fd))
* easy install, update, uninstall and overseer restore ([#24](https://github.com/lewk2/ps-legion-marketplace/issues/24)) ([1fb9fcd](https://github.com/lewk2/ps-legion-marketplace/commit/1fb9fcd7129b53b10026fe5c1691b2d5c0364176))
* **guardian:** Guardians and launch ([#167](https://github.com/lewk2/ps-legion-marketplace/issues/167)) ([7d94a79](https://github.com/lewk2/ps-legion-marketplace/commit/7d94a791a917f4db2e3df28506abbe5462a99463))
* **handoff:** keep the milestone stage through takeover and give the Judge one verdict line ([#228](https://github.com/lewk2/ps-legion-marketplace/issues/228)) ([b238569](https://github.com/lewk2/ps-legion-marketplace/commit/b238569d43c5bf0e6feaa896651ada58ce527f94))
* **hook:** list the knowledge hub at session start ([#131](https://github.com/lewk2/ps-legion-marketplace/issues/131)) ([ae66380](https://github.com/lewk2/ps-legion-marketplace/commit/ae663802d0f3a0fe5b0d8351df5d315acfb401ab))
* **hook:** run session startup in the installed environment ([#94](https://github.com/lewk2/ps-legion-marketplace/issues/94)) ([31fa4da](https://github.com/lewk2/ps-legion-marketplace/commit/31fa4da8cec27f8dc7fad3f4f2afa05dc7e383d3))
* **hooks:** start sessions without PowerShell ([#53](https://github.com/lewk2/ps-legion-marketplace/issues/53)) ([082253b](https://github.com/lewk2/ps-legion-marketplace/commit/082253b8ac9799fe0efbdf60299c68fcaec8f2c3))
* **hooks:** warn when a bound channel is not connected ([#33](https://github.com/lewk2/ps-legion-marketplace/issues/33)) ([df0fc29](https://github.com/lewk2/ps-legion-marketplace/commit/df0fc2903acd67896707a68b969499c580367ffe))
* **inbox:** add repository overseer messages ([#40](https://github.com/lewk2/ps-legion-marketplace/issues/40)) ([65f2e4d](https://github.com/lewk2/ps-legion-marketplace/commit/65f2e4d9bc8b07cc93058275b6241426bec2984c))
* **install:** add uninstall purge that removes every ps-ai trace ([#27](https://github.com/lewk2/ps-legion-marketplace/issues/27)) ([cd40a91](https://github.com/lewk2/ps-legion-marketplace/commit/cd40a91dd47d5f9ade37e45a93919045ae8f9de7))
* **install:** install legion as a uv tool ([#136](https://github.com/lewk2/ps-legion-marketplace/issues/136)) ([46526eb](https://github.com/lewk2/ps-legion-marketplace/commit/46526eb4fb569880a5fb2f41a0d23397e9795b02))
* **install:** one-line install for macOS and Linux that sets up PowerShell 7 ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** uninstall and purge from a footprint index ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **knowledge:** adopt Constructive Dissent and prove every method ([#150](https://github.com/lewk2/ps-legion-marketplace/issues/150)) ([00c6f91](https://github.com/lewk2/ps-legion-marketplace/commit/00c6f91064bf9a6b95be6299f0f3d4bdadc529cf))
* **knowledge:** ship a legion baseline and adopt it without questions ([#149](https://github.com/lewk2/ps-legion-marketplace/issues/149)) ([39dde79](https://github.com/lewk2/ps-legion-marketplace/commit/39dde79e43efd925322383fc84f36eb3da41f2e4))
* **lifecycle:** manage legion's lifecycle as one system ([#141](https://github.com/lewk2/ps-legion-marketplace/issues/141)) ([654d000](https://github.com/lewk2/ps-legion-marketplace/commit/654d00014a9fab9bb1dc3423f6506b21685152ab))
* **limits:** check several accounts in one call, in parallel ([#125](https://github.com/lewk2/ps-legion-marketplace/issues/125)) ([6f206a0](https://github.com/lewk2/ps-legion-marketplace/commit/6f206a05152db46428de067c405d89539514ea3f))
* **limits:** read live limits like each tool's usage screen ([#205](https://github.com/lewk2/ps-legion-marketplace/issues/205)) ([22e3412](https://github.com/lewk2/ps-legion-marketplace/commit/22e3412d0ae144b1b6b4218c819f3e26e8b8cc63))
* **limits:** show how much of each window is left ([#112](https://github.com/lewk2/ps-legion-marketplace/issues/112)) ([3ebacb1](https://github.com/lewk2/ps-legion-marketplace/commit/3ebacb1fb206caf7fc067a2f41426494678b131f))
* **limits:** show paid and included usage ([#223](https://github.com/lewk2/ps-legion-marketplace/issues/223)) ([0e912bf](https://github.com/lewk2/ps-legion-marketplace/commit/0e912bfea2bfdd72b84972ca3256a46db021473a))
* **limits:** tell the truth about account limits ([#196](https://github.com/lewk2/ps-legion-marketplace/issues/196)) ([8e10789](https://github.com/lewk2/ps-legion-marketplace/commit/8e10789277438fffd3ea07ede4b14eee232e307a))
* **mcp:** expose status and limits over stdio ([#89](https://github.com/lewk2/ps-legion-marketplace/issues/89)) ([26f9ce8](https://github.com/lewk2/ps-legion-marketplace/commit/26f9ce8c4879cf88dae87145de9ffc565a6b7a01))
* **memory:** remember facts where every tool reads them ([#187](https://github.com/lewk2/ps-legion-marketplace/issues/187)) ([07dcaf4](https://github.com/lewk2/ps-legion-marketplace/commit/07dcaf43d5e9a32a244fd7ac29aba6364395b0e1))
* **method:** Reflect, the fourth closing stage ([#159](https://github.com/lewk2/ps-legion-marketplace/issues/159)) ([18916a0](https://github.com/lewk2/ps-legion-marketplace/commit/18916a0e160b650579e148c8de23bd25ef2ca5ca))
* **overseer:** mark a stop for the owner with a waiting gate ([#169](https://github.com/lewk2/ps-legion-marketplace/issues/169)) ([e556ab4](https://github.com/lewk2/ps-legion-marketplace/commit/e556ab4be6e7ce4287106db4ed53fe2a25279c64))
* **overseer:** no run is left without a wait ([#195](https://github.com/lewk2/ps-legion-marketplace/issues/195)) ([51728a2](https://github.com/lewk2/ps-legion-marketplace/commit/51728a29f8dcfddb393ddecea71320f4a4b94233))
* **overseer:** one takeover brief and fewer limits checks ([#185](https://github.com/lewk2/ps-legion-marketplace/issues/185)) ([0de3dcd](https://github.com/lewk2/ps-legion-marketplace/commit/0de3dcde2e0642583c5363516922f7d2444b9067))
* **overseer:** re-plan when work drifts past its expected time ([#189](https://github.com/lewk2/ps-legion-marketplace/issues/189)) ([b4403ce](https://github.com/lewk2/ps-legion-marketplace/commit/b4403ce3161a775b7745ede4cc1325fb11ac636b))
* **overseer:** sweep the backlog when planning and finishing work ([#177](https://github.com/lewk2/ps-legion-marketplace/issues/177)) ([b82c0f7](https://github.com/lewk2/ps-legion-marketplace/commit/b82c0f76b300d6a0426bcd74db93acff0b8aed1c))
* **playground:** full usage run with real CLIs ([#143](https://github.com/lewk2/ps-legion-marketplace/issues/143)) ([b4f5151](https://github.com/lewk2/ps-legion-marketplace/commit/b4f51519d6ac92fd17052ae38fd045ec1cbb8a99))
* **python:** accounts and launchers in Python ([#69](https://github.com/lewk2/ps-legion-marketplace/issues/69)) ([b0746d1](https://github.com/lewk2/ps-legion-marketplace/commit/b0746d19a38a82d304e9ab00a000b136f8d4b581))
* **python:** add uv project and CLI bridge ([#37](https://github.com/lewk2/ps-legion-marketplace/issues/37)) ([c32bb95](https://github.com/lewk2/ps-legion-marketplace/commit/c32bb95374a12ab34360471f403b572ecc215845))
* **python:** channels in Python ([#65](https://github.com/lewk2/ps-legion-marketplace/issues/65)) ([ea156e0](https://github.com/lewk2/ps-legion-marketplace/commit/ea156e0cdfa77e94626bbcd9dbeac5e4df31e918))
* **python:** check for legion updates in Python ([#52](https://github.com/lewk2/ps-legion-marketplace/issues/52)) ([45041dc](https://github.com/lewk2/ps-legion-marketplace/commit/45041dccc56525bf25244b2e758f7fb5eabf9a48))
* **python:** footprints and settings core ([#67](https://github.com/lewk2/ps-legion-marketplace/issues/67)) ([c19597e](https://github.com/lewk2/ps-legion-marketplace/commit/c19597eb9e8a8257f6d83905f0d01c284d1ef1fb))
* **python:** Foundry accounts and runner in Python ([#70](https://github.com/lewk2/ps-legion-marketplace/issues/70)) ([982c3e4](https://github.com/lewk2/ps-legion-marketplace/commit/982c3e40b07ff5ad21b42385f5d76f2f8780547f))
* **python:** read account limits in Python ([#56](https://github.com/lewk2/ps-legion-marketplace/issues/56)) ([6b6be55](https://github.com/lewk2/ps-legion-marketplace/commit/6b6be5558cb3471981e7626b844aa7d227412189))
* **python:** refresh and app lifecycle in Python ([#71](https://github.com/lewk2/ps-legion-marketplace/issues/71)) ([23d1190](https://github.com/lewk2/ps-legion-marketplace/commit/23d11907e9a9ca77b399af8661369bbc1b0c9aef))
* **python:** rename the CLI to legion and parse arguments with Click ([#45](https://github.com/lewk2/ps-legion-marketplace/issues/45)) ([65f8951](https://github.com/lewk2/ps-legion-marketplace/commit/65f8951383063408bb5ca4575b12631acb8b47e3))
* **python:** repository setup in Python ([#64](https://github.com/lewk2/ps-legion-marketplace/issues/64)) ([1cc335e](https://github.com/lewk2/ps-legion-marketplace/commit/1cc335e84a340eb372903fdf24b27eaf7add089e))
* **python:** setup and add in Python ([#82](https://github.com/lewk2/ps-legion-marketplace/issues/82)) ([0989a8c](https://github.com/lewk2/ps-legion-marketplace/commit/0989a8c63d855eeb80c0a2730739824bb9ef21fe))
* **python:** show legion status in Python ([#55](https://github.com/lewk2/ps-legion-marketplace/issues/55)) ([f00157b](https://github.com/lewk2/ps-legion-marketplace/commit/f00157b2c4e740dba57fc5a502bd8dfd3c1edd96))
* **python:** take and release the overseer lease in Python ([#51](https://github.com/lewk2/ps-legion-marketplace/issues/51)) ([bc2cc84](https://github.com/lewk2/ps-legion-marketplace/commit/bc2cc84b698bb1511b4e0202e3812643ca904381))
* **python:** the installer lifecycle in Python ([#80](https://github.com/lewk2/ps-legion-marketplace/issues/80)) ([d970044](https://github.com/lewk2/ps-legion-marketplace/commit/d97004428ced416b13ab5850cec3bbe1dd2dc31e))
* **python:** the overseer launch in Python ([#78](https://github.com/lewk2/ps-legion-marketplace/issues/78)) ([a91899b](https://github.com/lewk2/ps-legion-marketplace/commit/a91899bdd5f0dcafd1a9cbdf45490bcaf901050d))
* **python:** tool installs in Python ([#77](https://github.com/lewk2/ps-legion-marketplace/issues/77)) ([5217d8f](https://github.com/lewk2/ps-legion-marketplace/commit/5217d8f24d35f5d7481f842210140a0662adac4a))
* **python:** typed status and limits services with JSON output ([#86](https://github.com/lewk2/ps-legion-marketplace/issues/86)) ([111b886](https://github.com/lewk2/ps-legion-marketplace/commit/111b88645b677dd3e4b4de16e2e8641ad89587dd))
* **python:** validate settings in Python with typed pydantic models ([#48](https://github.com/lewk2/ps-legion-marketplace/issues/48)) ([51583c5](https://github.com/lewk2/ps-legion-marketplace/commit/51583c5fad83705dc7a1a31e7887b4fbc0f2f64f))
* releases, CI and integration runs ([#17](https://github.com/lewk2/ps-legion-marketplace/issues/17)) ([8bdb409](https://github.com/lewk2/ps-legion-marketplace/commit/8bdb4096a868b75dc9350f691a603083fc4f4134))
* **remote:** set up and update a remote worker with one command ([#225](https://github.com/lewk2/ps-legion-marketplace/issues/225)) ([e3c112e](https://github.com/lewk2/ps-legion-marketplace/commit/e3c112e15d7921124110a51a6b2a83da25450894))
* rename ps-ai to legion ([#28](https://github.com/lewk2/ps-legion-marketplace/issues/28)) ([92aedc5](https://github.com/lewk2/ps-legion-marketplace/commit/92aedc50a9553ebc67e834e27ece664aadd87b54))
* run the legion command from the Python app in the legion folder ([#47](https://github.com/lewk2/ps-legion-marketplace/issues/47)) ([ad39f52](https://github.com/lewk2/ps-legion-marketplace/commit/ad39f520b5978bbd37789ca03481c30c0ed7a219))
* **setup:** add legion to the shell profile PATH on macOS and Linux ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **setup:** allow the overseer to start legion members in Claude ([#31](https://github.com/lewk2/ps-legion-marketplace/issues/31)) ([f323f76](https://github.com/lewk2/ps-legion-marketplace/commit/f323f766b88a71774df100cd6a937fbb4bfeab1e))
* **setup:** install the llm-wiki knowledge base in every account ([#127](https://github.com/lewk2/ps-legion-marketplace/issues/127)) ([0e8cf25](https://github.com/lewk2/ps-legion-marketplace/commit/0e8cf25e0d4b73a150232e72a8f66619a2035996))
* **setup:** prove the knowledge wiki on three systems; turning it off removes it ([#129](https://github.com/lewk2/ps-legion-marketplace/issues/129)) ([0bd29af](https://github.com/lewk2/ps-legion-marketplace/commit/0bd29af68e22250e56c3fd22dec718e5e0fcf368))
* **setup:** put the knowledge hub under git ([#134](https://github.com/lewk2/ps-legion-marketplace/issues/134)) ([4257878](https://github.com/lewk2/ps-legion-marketplace/commit/4257878a456765a42c7474729458213f9faceff2))
* **skills:** confirm channel requests with a reaction ([#16](https://github.com/lewk2/ps-legion-marketplace/issues/16)) ([b5ef24b](https://github.com/lewk2/ps-legion-marketplace/commit/b5ef24b40c37a33ed6d82d11bdb2cf9bfccb985a))
* **status:** list recently closed dispatches ([#232](https://github.com/lewk2/ps-legion-marketplace/issues/232)) ([191174e](https://github.com/lewk2/ps-legion-marketplace/commit/191174e7752d4efd1fe7b0e73fe858490041880f))
* **strategy:** goals, milestones and backlog as work items ([#154](https://github.com/lewk2/ps-legion-marketplace/issues/154)) ([a12814b](https://github.com/lewk2/ps-legion-marketplace/commit/a12814b24f16f03a8c8b0f257b3e4d234cfbdfb0))
* **strategy:** harden methods and track small requests as tasks ([#155](https://github.com/lewk2/ps-legion-marketplace/issues/155)) ([be211ee](https://github.com/lewk2/ps-legion-marketplace/commit/be211eeb4ae1dfb0d13ffe1d872af7172d72f4b4))
* **strategy:** record the milestone stage on the milestone ([#233](https://github.com/lewk2/ps-legion-marketplace/issues/233)) ([218bb6f](https://github.com/lewk2/ps-legion-marketplace/commit/218bb6f7a2c52e75e12d343d50dd6424b0480c3b))
* **telegram:** give each overseer its own bot ([#38](https://github.com/lewk2/ps-legion-marketplace/issues/38)) ([3b52015](https://github.com/lewk2/ps-legion-marketplace/commit/3b5201524e1a52bd624fedb423917719925471a2))
* **telegram:** run Telegram on Codex through a bridge and send script ([#41](https://github.com/lewk2/ps-legion-marketplace/issues/41)) ([cf439d2](https://github.com/lewk2/ps-legion-marketplace/commit/cf439d24fda9e2be69ad75276fb27a854282c506))
* **telegram:** set the bot command menu ([#157](https://github.com/lewk2/ps-legion-marketplace/issues/157)) ([50dd3ce](https://github.com/lewk2/ps-legion-marketplace/commit/50dd3cef770460eb9f411075cd25154d503c3721))
* transfer Guardians between repositories and give channels ([#181](https://github.com/lewk2/ps-legion-marketplace/issues/181)) ([97b7499](https://github.com/lewk2/ps-legion-marketplace/commit/97b7499cc3582b84e5563ec17cdc74dfac645838))
* **voice:** offline voice skill; Telegram audio in and out ([#146](https://github.com/lewk2/ps-legion-marketplace/issues/146)) ([d16e48c](https://github.com/lewk2/ps-legion-marketplace/commit/d16e48c14814306366be10e52eb25bba06c3c323))


### Fixes

* align the repository with the legion methods ([#158](https://github.com/lewk2/ps-legion-marketplace/issues/158)) ([febad83](https://github.com/lewk2/ps-legion-marketplace/commit/febad83c9f351704564351358434bdac8eac9b8a))
* **channels:** connect current channels on a bare launch and warn the owner on the channel ([#179](https://github.com/lewk2/ps-legion-marketplace/issues/179)) ([bb97d28](https://github.com/lewk2/ps-legion-marketplace/commit/bb97d284684ec6bba0042dd74058dbc0226de273))
* **ci:** pass the source fallback only on a direct main push ([#34](https://github.com/lewk2/ps-legion-marketplace/issues/34)) ([b81f52c](https://github.com/lewk2/ps-legion-marketplace/commit/b81f52c867e2ea861c425f8ecded83cba0e3598c))
* **ci:** pass the token to the report timing step ([#42](https://github.com/lewk2/ps-legion-marketplace/issues/42)) ([664ffbf](https://github.com/lewk2/ps-legion-marketplace/commit/664ffbf89ec5cad67d74b14d42d4d35f210708e3))
* **claude:** legion runs never start channel plugins ([#18](https://github.com/lewk2/ps-legion-marketplace/issues/18)) ([dbbd838](https://github.com/lewk2/ps-legion-marketplace/commit/dbbd838093edde9ff72af2fc1c98aef44fc31870))
* **cli:** list every account for a bare legion limits ([#106](https://github.com/lewk2/ps-legion-marketplace/issues/106)) ([3e80cbb](https://github.com/lewk2/ps-legion-marketplace/commit/3e80cbb66e26b637301a5cf7c2199823c3c84912))
* close milestone 2 review findings on test fences and wording ([#57](https://github.com/lewk2/ps-legion-marketplace/issues/57)) ([8858f83](https://github.com/lewk2/ps-legion-marketplace/commit/8858f83a25329686cd02c059c3fbc6ed9cdc4fbd))
* close milestone 2 third review findings ([#62](https://github.com/lewk2/ps-legion-marketplace/issues/62)) ([e5e68dd](https://github.com/lewk2/ps-legion-marketplace/commit/e5e68ddf5a84a8170bfe56a944c589fcce1bed3e))
* **dispatch:** keep the commits of a failed or stopped build ([#220](https://github.com/lewk2/ps-legion-marketplace/issues/220)) ([685a45d](https://github.com/lewk2/ps-legion-marketplace/commit/685a45d29eb3bd2f7f745251b2f4e24fd5bb1aa4))
* **dispatch:** tell members where to write the collected report ([#219](https://github.com/lewk2/ps-legion-marketplace/issues/219)) ([51d5898](https://github.com/lewk2/ps-legion-marketplace/commit/51d589854743254a9d6e876b1c6a1b6e8f12ec82))
* drop an unreachable raise and two stale doc lines ([#124](https://github.com/lewk2/ps-legion-marketplace/issues/124)) ([fbc5e14](https://github.com/lewk2/ps-legion-marketplace/commit/fbc5e1453bb5f169aa6a3ede4e02e76db693bdfc))
* **install:** keep account launchers across reinstall ([#25](https://github.com/lewk2/ps-legion-marketplace/issues/25)) ([dd1f1e2](https://github.com/lewk2/ps-legion-marketplace/commit/dd1f1e24ff3b8bec7902c00fb609f3ddbf22a5e6))
* **install:** PowerShell 7.4 is the minimum ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** record only what legion adds and ask before recording it ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** refuse a linked ~/.legion/bin and stop purge when records changed after its preview ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** remove the owner command when its last target is uninstalled ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** resolve milestone four release findings ([#85](https://github.com/lewk2/ps-legion-marketplace/issues/85)) ([55704fd](https://github.com/lewk2/ps-legion-marketplace/commit/55704fdbc2d0fda5e0d3f4ddc42edfa66ca09c1f))
* **install:** show bootstrap prompts, progress and result ([#139](https://github.com/lewk2/ps-legion-marketplace/issues/139)) ([bb815b9](https://github.com/lewk2/ps-legion-marketplace/commit/bb815b9097df1508104ea94ab73f9b29a772109a))
* **lease:** find the agent session from Git Bash on Windows ([#107](https://github.com/lewk2/ps-legion-marketplace/issues/107)) ([3cd257e](https://github.com/lewk2/ps-legion-marketplace/commit/3cd257ec963841a73dcfc9ca8cae93cfb229ecae))
* **lease:** keep a same-tick parent in the process chain ([#81](https://github.com/lewk2/ps-legion-marketplace/issues/81)) ([30e9a0a](https://github.com/lewk2/ps-legion-marketplace/commit/30e9a0a05e6265a6e16ca2e172c9d0f8f672b52e))
* **lease:** Legion refuses writes from a session without the lease ([#165](https://github.com/lewk2/ps-legion-marketplace/issues/165)) ([937327d](https://github.com/lewk2/ps-legion-marketplace/commit/937327dc21d011360025074728e57a033210305b))
* **lease:** never record the Codex app-server as the owner ([#97](https://github.com/lewk2/ps-legion-marketplace/issues/97)) ([476f10a](https://github.com/lewk2/ps-legion-marketplace/commit/476f10a9bc0059dbe3a9b04965e4c3190c8bac32))
* **lease:** skip the legion launcher when finding the session ([#75](https://github.com/lewk2/ps-legion-marketplace/issues/75)) ([cd8585c](https://github.com/lewk2/ps-legion-marketplace/commit/cd8585cf1cf28cd651637f997f18345ea4fc3381))
* **lease:** the launched session proves it owns the lease ([#161](https://github.com/lewk2/ps-legion-marketplace/issues/161)) ([e41ca43](https://github.com/lewk2/ps-legion-marketplace/commit/e41ca43134c493a6d312e916a011359693ba779b))
* **legion:** own pending results through resolution ([#91](https://github.com/lewk2/ps-legion-marketplace/issues/91)) ([cd2cb9d](https://github.com/lewk2/ps-legion-marketplace/commit/cd2cb9dcf501434e61f520cc1025bb27a96b351a))
* **limits:** limit checks no longer load the current repository's settings and hooks ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **limits:** renew an expired Claude access token and allow a cold client start ([#222](https://github.com/lewk2/ps-legion-marketplace/issues/222)) ([8a7447d](https://github.com/lewk2/ps-legion-marketplace/commit/8a7447d4a354e402a12f1600e736b552f0daa55f))
* **limits:** warn before the overseer's own limits run out ([#162](https://github.com/lewk2/ps-legion-marketplace/issues/162)) ([75a1b90](https://github.com/lewk2/ps-legion-marketplace/commit/75a1b90e8c7c737619d58af0d02791d958d674c8))
* **mcp:** cancel tool calls at the boundary with psutil ([#98](https://github.com/lewk2/ps-legion-marketplace/issues/98)) ([0f195ce](https://github.com/lewk2/ps-legion-marketplace/commit/0f195ce2ae21419020ef613b10d56a30718be7e8))
* **mcp:** register the MCP server where Codex reads it ([#102](https://github.com/lewk2/ps-legion-marketplace/issues/102)) ([2459764](https://github.com/lewk2/ps-legion-marketplace/commit/24597645768c3fd34323a1128ceca787c3e3cba4))
* milestone 3 end-review fixes ([#74](https://github.com/lewk2/ps-legion-marketplace/issues/74)) ([9fc61dc](https://github.com/lewk2/ps-legion-marketplace/commit/9fc61dc9fa61eaa73de2f82ad6227a783df32a19))
* **overseer:** keep a Codex overseer on Telegram reachable ([#43](https://github.com/lewk2/ps-legion-marketplace/issues/43)) ([bff29a4](https://github.com/lewk2/ps-legion-marketplace/commit/bff29a44b9f9f7f56b677c1f0517187646a8e40d))
* **overseer:** keep watch on pending results per tool ([#96](https://github.com/lewk2/ps-legion-marketplace/issues/96)) ([2070ab8](https://github.com/lewk2/ps-legion-marketplace/commit/2070ab8294ea526cd5a75f558c2d077e7db46d50))
* **overseer:** say when a channel's bot folder or token is missing ([#54](https://github.com/lewk2/ps-legion-marketplace/issues/54)) ([9505b2a](https://github.com/lewk2/ps-legion-marketplace/commit/9505b2a9a48f3c3fa17510847f1fbb96bc0b4dbc))
* **overseer:** select independent agents by task ([#92](https://github.com/lewk2/ps-legion-marketplace/issues/92)) ([c4e2a2a](https://github.com/lewk2/ps-legion-marketplace/commit/c4e2a2a9e6cf44f4a8bebbeb001868b5af68f14b))
* **overseer:** trim routing and Telegram voice rules ([#100](https://github.com/lewk2/ps-legion-marketplace/issues/100)) ([d377896](https://github.com/lewk2/ps-legion-marketplace/commit/d37789641db31d756c5dd09eb4bd86da5e5b7406))
* point links and defaults to ps-legion-marketplace ([#30](https://github.com/lewk2/ps-legion-marketplace/issues/30)) ([258fb6f](https://github.com/lewk2/ps-legion-marketplace/commit/258fb6fe23c5373a1a222df99044d4cee57f3600))
* **python:** close milestone 2 review findings on process, lease and cache robustness ([#58](https://github.com/lewk2/ps-legion-marketplace/issues/58)) ([2945179](https://github.com/lewk2/ps-legion-marketplace/commit/2945179cef347ed7f6026816f7edd5fb6565875b))
* **python:** close milestone 2 second review findings on lease, nudge and update ([#60](https://github.com/lewk2/ps-legion-marketplace/issues/60)) ([bdf312c](https://github.com/lewk2/ps-legion-marketplace/commit/bdf312c5969c900a3c871da4a850a17d6067f52b))
* **remote:** report an expired SSH deadline reliably ([#227](https://github.com/lewk2/ps-legion-marketplace/issues/227)) ([aa90da8](https://github.com/lewk2/ps-legion-marketplace/commit/aa90da899b23aed4b52276f7263d032f476770bc))
* **runs:** stop the macOS run supervisor from spinning the CPU ([#216](https://github.com/lewk2/ps-legion-marketplace/issues/216)) ([d7a4304](https://github.com/lewk2/ps-legion-marketplace/commit/d7a43048a99952cea8caa6567ffd864e42bce0b7))
* **self-update:** open the relaunch console minimized and unfocused ([#147](https://github.com/lewk2/ps-legion-marketplace/issues/147)) ([4464da4](https://github.com/lewk2/ps-legion-marketplace/commit/4464da42da39eec62cdb09cf5f8f41d9bb179808))
* session issues found on 0.37.0 ([#209](https://github.com/lewk2/ps-legion-marketplace/issues/209)) ([a7259e4](https://github.com/lewk2/ps-legion-marketplace/commit/a7259e4bf2ec625e45147ea91fcbbe1f46676831))
* **telegram:** honor owner voice and format ([#93](https://github.com/lewk2/ps-legion-marketplace/issues/93)) ([0e08c19](https://github.com/lewk2/ps-legion-marketplace/commit/0e08c197ce237efa606cda27cf5be74ef3867d5c))
* **tests:** keep tests out of the real user PATH ([#49](https://github.com/lewk2/ps-legion-marketplace/issues/49)) ([ba7af00](https://github.com/lewk2/ps-legion-marketplace/commit/ba7af007ca8cd66c41f69b4d705a8abad2571be3))
* **update:** relaunch with the updated Legion ([#163](https://github.com/lewk2/ps-legion-marketplace/issues/163)) ([528c21e](https://github.com/lewk2/ps-legion-marketplace/commit/528c21e13405b08bd3693c0c9d4301dab19026aa))
* **update:** show progress and bound each tool command ([#199](https://github.com/lewk2/ps-legion-marketplace/issues/199)) ([a32fef2](https://github.com/lewk2/ps-legion-marketplace/commit/a32fef2b987abd27e13ab8887fecbd018d751be6))
* **update:** show progress and stop a slow self-update check early ([#174](https://github.com/lewk2/ps-legion-marketplace/issues/174)) ([9fede0e](https://github.com/lewk2/ps-legion-marketplace/commit/9fede0e21e5959ef2250abccd2c01cb1f008eaf1))
* **update:** write generated files with the new version ([#108](https://github.com/lewk2/ps-legion-marketplace/issues/108)) ([a3660da](https://github.com/lewk2/ps-legion-marketplace/commit/a3660da063effdbc2ed0ccb07cb846364f3f8356))
* **windows:** Guardian menu hint, Terminal relaunch and hidden helper windows ([#171](https://github.com/lewk2/ps-legion-marketplace/issues/171)) ([daafcc0](https://github.com/lewk2/ps-legion-marketplace/commit/daafcc0fbda2a7951234f3e53f131be6ac1fde7b))
* **windows:** start the remote worker supervisor with a hidden console ([#207](https://github.com/lewk2/ps-legion-marketplace/issues/207)) ([93fe42c](https://github.com/lewk2/ps-legion-marketplace/commit/93fe42c9ef51496e47bd53575892c5dfcbb6cc6e))
* **windows:** start the remote worker supervisor with a hidden console, not detached ([93fe42c](https://github.com/lewk2/ps-legion-marketplace/commit/93fe42c9ef51496e47bd53575892c5dfcbb6cc6e))


### Documentation

* add release summary to the GitHub Release, not the release pull request ([#22](https://github.com/lewk2/ps-legion-marketplace/issues/22)) ([ede19d2](https://github.com/lewk2/ps-legion-marketplace/commit/ede19d2ab4640d26d27d9ca5c694003463986a92))
* **agents:** keep tracked GitHub issues in step with the roadmap ([#192](https://github.com/lewk2/ps-legion-marketplace/issues/192)) ([09ee662](https://github.com/lewk2/ps-legion-marketplace/commit/09ee6628494457736ea1de850d8508dbd559f48f))
* describe the bootstrap, update and catalog; drop duplicate account verbs ([#120](https://github.com/lewk2/ps-legion-marketplace/issues/120)) ([326e974](https://github.com/lewk2/ps-legion-marketplace/commit/326e9742137e7ca441f6877bba2e13dd13c5e90e))
* one home per rule in the skills; trim the reference to what is true now ([#122](https://github.com/lewk2/ps-legion-marketplace/issues/122)) ([3f7897d](https://github.com/lewk2/ps-legion-marketplace/commit/3f7897d87407791fc3def00aed96ddcf63b5cc2d))
* **overseer:** make simplicity and doc precision part of every task and review ([#221](https://github.com/lewk2/ps-legion-marketplace/issues/221)) ([ffc7c7f](https://github.com/lewk2/ps-legion-marketplace/commit/ffc7c7f0fab30c5cbaaf120800348bae40594e73))
* **overseer:** pace check covers the whole request ([#200](https://github.com/lewk2/ps-legion-marketplace/issues/200)) ([66e8651](https://github.com/lewk2/ps-legion-marketplace/commit/66e8651738ec439f07fe4560845d8455ec2900d8))
* **overseer:** read the owner notes again before each launch and review ([#111](https://github.com/lewk2/ps-legion-marketplace/issues/111)) ([75473de](https://github.com/lewk2/ps-legion-marketplace/commit/75473de8f90678d184ea261ee4e4a4712064c47e))
* **overseer:** three rules at the top of the checklist ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **readme:** open with the problem Legion solves ([#166](https://github.com/lewk2/ps-legion-marketplace/issues/166)) ([ba56ddf](https://github.com/lewk2/ps-legion-marketplace/commit/ba56ddf0d69864e14290bfbea37855e49fe017e9))
* **readme:** tell why Legion exists and what it gives ([#186](https://github.com/lewk2/ps-legion-marketplace/issues/186)) ([356a06e](https://github.com/lewk2/ps-legion-marketplace/commit/356a06e0187c5d998b7b86b86b69eb61c84ef2e3))
* **skills:** read the lease from status ([#152](https://github.com/lewk2/ps-legion-marketplace/issues/152)) ([6ae58f9](https://github.com/lewk2/ps-legion-marketplace/commit/6ae58f9ab06ad9309ff5b7603177799311d14bdd))


### Refactoring

* **dispatch:** one worker entry for every placement ([#213](https://github.com/lewk2/ps-legion-marketplace/issues/213)) ([8319ee6](https://github.com/lewk2/ps-legion-marketplace/commit/8319ee6e102e6945ad2cc02658c9fa33cee75983))
* **installer:** typed tools catalog; honour registered account commands ([#114](https://github.com/lewk2/ps-legion-marketplace/issues/114)) ([35d07a8](https://github.com/lewk2/ps-legion-marketplace/commit/35d07a89cbf4db2610949db55036b6538ec52524))
* **install:** uninstall through the tools' own commands and a system shell delete ([#118](https://github.com/lewk2/ps-legion-marketplace/issues/118)) ([a3853a1](https://github.com/lewk2/ps-legion-marketplace/commit/a3853a19d0b86d0fa12c71ba3f6d02aa4d1e00bf))
* manual update only; no conductor, no transfer ([#210](https://github.com/lewk2/ps-legion-marketplace/issues/210)) ([9ef3715](https://github.com/lewk2/ps-legion-marketplace/commit/9ef37153272a35659d031e70463b936a20b34bf4))
* overseer and setup use Python validate and lease ([#72](https://github.com/lewk2/ps-legion-marketplace/issues/72)) ([7fc506c](https://github.com/lewk2/ps-legion-marketplace/commit/7fc506c2d24f41f8ece0e6739c81e2ccdce7cde6))
* **python:** group runtime modules by package ([#88](https://github.com/lewk2/ps-legion-marketplace/issues/88)) ([6b029ac](https://github.com/lewk2/ps-legion-marketplace/commit/6b029acfe6a3d80c9c568a3eaf084009606e3c92))
* **python:** one home for each generic job ([#105](https://github.com/lewk2/ps-legion-marketplace/issues/105)) ([8ac472c](https://github.com/lewk2/ps-legion-marketplace/commit/8ac472c066fc3603173c8efa1411fafe978919f1))
* **python:** one persisted-file lifecycle; fix installer findings ([#113](https://github.com/lewk2/ps-legion-marketplace/issues/113)) ([19538b0](https://github.com/lewk2/ps-legion-marketplace/commit/19538b0341f629f598a3c3750893baa22c64ec98))
* **python:** purification fixes from the milestone 5 review ([#121](https://github.com/lewk2/ps-legion-marketplace/issues/121)) ([244226a](https://github.com/lewk2/ps-legion-marketplace/commit/244226a64dec842eb2461741761ade14a38d2a31))
* **python:** trim overseer sessions, dry runs and unread settings ([#119](https://github.com/lewk2/ps-legion-marketplace/issues/119)) ([d6f5883](https://github.com/lewk2/ps-legion-marketplace/commit/d6f5883222301d9967ff256a95b6b17cb55a65b9))
* **python:** typed limits readers and milestone 2 purification ([#59](https://github.com/lewk2/ps-legion-marketplace/issues/59)) ([7fae00b](https://github.com/lewk2/ps-legion-marketplace/commit/7fae00b111053e98f810968f73be0d05203d99ed))
* **python:** use httpx, filelock and click for generic jobs ([#104](https://github.com/lewk2/ps-legion-marketplace/issues/104)) ([ae2a4a4](https://github.com/lewk2/ps-legion-marketplace/commit/ae2a4a4d283b6cf0a3e9805b761ac3873adb9e1a))
* **python:** use psutil for process parts and clean the launch environment ([#101](https://github.com/lewk2/ps-legion-marketplace/issues/101)) ([892a705](https://github.com/lewk2/ps-legion-marketplace/commit/892a7052f2d6211b74f281e2e4d3c695c1559845))
* **settings:** generate the schema files from the models ([#103](https://github.com/lewk2/ps-legion-marketplace/issues/103)) ([27ff5df](https://github.com/lewk2/ps-legion-marketplace/commit/27ff5dfb50fd0d922a8f5774b6942d06cd7c3259))


### Tests

* close milestone 2 second review findings on fences, flaky tests and wording ([#61](https://github.com/lewk2/ps-legion-marketplace/issues/61)) ([4abf8fe](https://github.com/lewk2/ps-legion-marketplace/commit/4abf8fec704be087f5ab49042e068a33670382ff))
* drop dead fixtures and duplicate tests; fence sockets in pytest ([#123](https://github.com/lewk2/ps-legion-marketplace/issues/123)) ([27dca5b](https://github.com/lewk2/ps-legion-marketplace/commit/27dca5b695fb503e4c2da3a07964748e33b07543))
* fast unit suite, integration after merge and at release ([#203](https://github.com/lewk2/ps-legion-marketplace/issues/203)) ([02f4ac1](https://github.com/lewk2/ps-legion-marketplace/commit/02f4ac1f47d00dea4f7aa83532ee076ff9b4f910))
* fence Git config for every Python test ([#68](https://github.com/lewk2/ps-legion-marketplace/issues/68)) ([bc55d86](https://github.com/lewk2/ps-legion-marketplace/commit/bc55d865c54f90054252395b3755e7c9820de69f))
* **install:** cover the dry-run overseer and the remote bootstrap ([#117](https://github.com/lewk2/ps-legion-marketplace/issues/117)) ([8277be1](https://github.com/lewk2/ps-legion-marketplace/commit/8277be156cdf81ed6fa359cb2285d7425c72d544))
* **integration:** milestone 3 verbs without pwsh ([#73](https://github.com/lewk2/ps-legion-marketplace/issues/73)) ([b252925](https://github.com/lewk2/ps-legion-marketplace/commit/b252925202d95be012b1b4f5abc095ed4c262439))
* **integration:** prove the first update from 0.17.0 ([#99](https://github.com/lewk2/ps-legion-marketplace/issues/99)) ([7e54cc6](https://github.com/lewk2/ps-legion-marketplace/commit/7e54cc6f990b93849bd4fc9d2b62143f897cc67b))
* **integration:** the integration runner in Python ([#83](https://github.com/lewk2/ps-legion-marketplace/issues/83)) ([252779a](https://github.com/lewk2/ps-legion-marketplace/commit/252779a73ec276699fad6c207f16ecf93bd65fcb))
* **mcp:** stabilize limits tests on Windows ([c0e38e4](https://github.com/lewk2/ps-legion-marketplace/commit/c0e38e43e40f64d47d44f2af08f77b8119764fcb))
* port repository checks to pytest; one root pyproject.toml ([#133](https://github.com/lewk2/ps-legion-marketplace/issues/133)) ([109c13e](https://github.com/lewk2/ps-legion-marketplace/commit/109c13e36809ffc6ebdf074fc1ed52ca88194477))
* **python:** audit what the plugin and the app copy ship ([#116](https://github.com/lewk2/ps-legion-marketplace/issues/116)) ([ce75789](https://github.com/lewk2/ps-legion-marketplace/commit/ce757891069b3ea838ac73a47c247a89d57c13f5))
* **python:** fence the real user PATH in every test ([#95](https://github.com/lewk2/ps-legion-marketplace/issues/95)) ([a4028ce](https://github.com/lewk2/ps-legion-marketplace/commit/a4028ce7c5f71004210990477236dc96f702b22d))
* **remote:** keep worker tests independent of Legion's version ([#231](https://github.com/lewk2/ps-legion-marketplace/issues/231)) ([7ef424e](https://github.com/lewk2/ps-legion-marketplace/commit/7ef424e279ddcb7d8cff532bcd4a5b3d17089fea))
* run pytest in parallel ([#135](https://github.com/lewk2/ps-legion-marketplace/issues/135)) ([5790fa0](https://github.com/lewk2/ps-legion-marketplace/commit/5790fa06d20714af82864716ca6dca5fcf6ea5d3))
* run the install.ps1 bootstrap tests in pytest ([#176](https://github.com/lewk2/ps-legion-marketplace/issues/176)) ([f181143](https://github.com/lewk2/ps-legion-marketplace/commit/f181143816e2d888a76dc2684949cb657093cdf4))
* stabilise two flaky Windows tests ([#137](https://github.com/lewk2/ps-legion-marketplace/issues/137)) ([c0e38e4](https://github.com/lewk2/ps-legion-marketplace/commit/c0e38e43e40f64d47d44f2af08f77b8119764fcb))
* tolerate same-tick process starts in the chain test ([30e9a0a](https://github.com/lewk2/ps-legion-marketplace/commit/30e9a0a05e6265a6e16ca2e172c9d0f8f672b52e))
* use the system temp folder ([#226](https://github.com/lewk2/ps-legion-marketplace/issues/226)) ([124cc6b](https://github.com/lewk2/ps-legion-marketplace/commit/124cc6bfd421dc752aaca94fd33d5e1ef38a4cbb))

## [0.41.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.40.0...v0.41.0) (2026-12-10)


### Features

* **handoff:** keep the milestone stage through takeover and give the Judge one verdict line ([#228](https://github.com/BlackGad/ps-legion-marketplace/issues/228)) ([b238569](https://github.com/BlackGad/ps-legion-marketplace/commit/b238569d43c5bf0e6feaa896651ada58ce527f94))
* **remote:** set up and update a remote worker with one command ([#225](https://github.com/BlackGad/ps-legion-marketplace/issues/225)) ([e3c112e](https://github.com/BlackGad/ps-legion-marketplace/commit/e3c112e15d7921124110a51a6b2a83da25450894))


### Documentation

* **overseer:** make simplicity and doc precision part of every task and review ([#221](https://github.com/BlackGad/ps-legion-marketplace/issues/221)) ([ffc7c7f](https://github.com/BlackGad/ps-legion-marketplace/commit/ffc7c7f0fab30c5cbaaf120800348bae40594e73))


### Tests

* **remote:** keep worker tests independent of Legion's version ([#231](https://github.com/BlackGad/ps-legion-marketplace/issues/231)) ([7ef424e](https://github.com/BlackGad/ps-legion-marketplace/commit/7ef424e279ddcb7d8cff532bcd4a5b3d17089fea))

## [0.40.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.39.0...v0.40.0) (2026-12-10)


### Features

* **limits:** show paid and included usage ([#223](https://github.com/BlackGad/ps-legion-marketplace/issues/223)) ([0e912bf](https://github.com/BlackGad/ps-legion-marketplace/commit/0e912bfea2bfdd72b84972ca3256a46db021473a))


### Fixes

* **dispatch:** keep the commits of a failed or stopped build ([#220](https://github.com/BlackGad/ps-legion-marketplace/issues/220)) ([685a45d](https://github.com/BlackGad/ps-legion-marketplace/commit/685a45d29eb3bd2f7f745251b2f4e24fd5bb1aa4))
* **dispatch:** tell members where to write the collected report ([#219](https://github.com/BlackGad/ps-legion-marketplace/issues/219)) ([51d5898](https://github.com/BlackGad/ps-legion-marketplace/commit/51d589854743254a9d6e876b1c6a1b6e8f12ec82))
* **limits:** renew an expired Claude access token and allow a cold client start ([#222](https://github.com/BlackGad/ps-legion-marketplace/issues/222)) ([8a7447d](https://github.com/BlackGad/ps-legion-marketplace/commit/8a7447d4a354e402a12f1600e736b552f0daa55f))
* **remote:** report an expired SSH deadline reliably ([#227](https://github.com/BlackGad/ps-legion-marketplace/issues/227)) ([aa90da8](https://github.com/BlackGad/ps-legion-marketplace/commit/aa90da899b23aed4b52276f7263d032f476770bc))


### Tests

* use the system temp folder ([#226](https://github.com/BlackGad/ps-legion-marketplace/issues/226)) ([124cc6b](https://github.com/BlackGad/ps-legion-marketplace/commit/124cc6bfd421dc752aaca94fd33d5e1ef38a4cbb))

## [0.39.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.38.0...v0.39.0) (2026-12-09)


### Features

* **container:** container environments ([#215](https://github.com/BlackGad/ps-legion-marketplace/issues/215)) ([0ebc356](https://github.com/BlackGad/ps-legion-marketplace/commit/0ebc356cca6cb2df072ee1acd93f963495a36c98))


### Fixes

* **runs:** stop the macOS run supervisor from spinning the CPU ([#216](https://github.com/BlackGad/ps-legion-marketplace/issues/216)) ([d7a4304](https://github.com/BlackGad/ps-legion-marketplace/commit/d7a43048a99952cea8caa6567ffd864e42bce0b7))


### Refactoring

* **dispatch:** one worker entry for every placement ([#213](https://github.com/BlackGad/ps-legion-marketplace/issues/213)) ([8319ee6](https://github.com/BlackGad/ps-legion-marketplace/commit/8319ee6e102e6945ad2cc02658c9fa33cee75983))

## [0.38.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.37.0...v0.38.0) (2026-12-08)


### Features

* **accounts:** set up any account by its worker ([#208](https://github.com/BlackGad/ps-legion-marketplace/issues/208)) ([4a3eac4](https://github.com/BlackGad/ps-legion-marketplace/commit/4a3eac4c39530bb5705bb2c93cb3054a83f6e5e1))


### Fixes

* session issues found on 0.37.0 ([#209](https://github.com/BlackGad/ps-legion-marketplace/issues/209)) ([a7259e4](https://github.com/BlackGad/ps-legion-marketplace/commit/a7259e4bf2ec625e45147ea91fcbbe1f46676831))

## [0.37.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.36.0...v0.37.0) (2026-12-07)


### ⚠ BREAKING CHANGES

* **dispatch:** SSH hosts and workers must both speak exchange protocol 2 for the Claude quota reply.
* **limits:** SSH hosts and workers must both speak exchange protocol 2 for the Claude quota reply.

### Features

* **dispatch:** one run lifecycle for every mode ([#206](https://github.com/BlackGad/ps-legion-marketplace/issues/206)) ([2da31c1](https://github.com/BlackGad/ps-legion-marketplace/commit/2da31c1f0cbe4f09dc0fee4c4d0c3cf9657194a4))
* **dispatch:** run members on a remote worker over SSH ([#204](https://github.com/BlackGad/ps-legion-marketplace/issues/204)) ([5d31b68](https://github.com/BlackGad/ps-legion-marketplace/commit/5d31b6855500185c4df6c54ba83be6770082cd47))
* **dispatch:** send attachments with the brief ([#198](https://github.com/BlackGad/ps-legion-marketplace/issues/198)) ([2e23904](https://github.com/BlackGad/ps-legion-marketplace/commit/2e2390499619cc930e27bfdf07518efbe78223fd))
* **limits:** read live limits like each tool's usage screen ([#205](https://github.com/BlackGad/ps-legion-marketplace/issues/205)) ([22e3412](https://github.com/BlackGad/ps-legion-marketplace/commit/22e3412d0ae144b1b6b4218c819f3e26e8b8cc63))


### Fixes

* **update:** show progress and bound each tool command ([#199](https://github.com/BlackGad/ps-legion-marketplace/issues/199)) ([a32fef2](https://github.com/BlackGad/ps-legion-marketplace/commit/a32fef2b987abd27e13ab8887fecbd018d751be6))
* **windows:** start the remote worker supervisor with a hidden console ([#207](https://github.com/BlackGad/ps-legion-marketplace/issues/207)) ([93fe42c](https://github.com/BlackGad/ps-legion-marketplace/commit/93fe42c9ef51496e47bd53575892c5dfcbb6cc6e))
* **windows:** start the remote worker supervisor with a hidden console, not detached ([93fe42c](https://github.com/BlackGad/ps-legion-marketplace/commit/93fe42c9ef51496e47bd53575892c5dfcbb6cc6e))


### Documentation

* **overseer:** pace check covers the whole request ([#200](https://github.com/BlackGad/ps-legion-marketplace/issues/200)) ([66e8651](https://github.com/BlackGad/ps-legion-marketplace/commit/66e8651738ec439f07fe4560845d8455ec2900d8))


### Tests

* fast unit suite, integration after merge and at release ([#203](https://github.com/BlackGad/ps-legion-marketplace/issues/203)) ([02f4ac1](https://github.com/BlackGad/ps-legion-marketplace/commit/02f4ac1f47d00dea4f7aa83532ee076ff9b4f910))

## [0.36.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.35.0...v0.36.0) (2026-12-06)


### Features

* **dispatch:** Contained security level for members ([#193](https://github.com/BlackGad/ps-legion-marketplace/issues/193)) ([76b6acd](https://github.com/BlackGad/ps-legion-marketplace/commit/76b6acdbba51fd5039b67a7cb10f2de370055e9b))
* **dispatch:** let contained members use the project's own toolchain ([#197](https://github.com/BlackGad/ps-legion-marketplace/issues/197)) ([9fbd723](https://github.com/BlackGad/ps-legion-marketplace/commit/9fbd723fe64e70dd32c493f56e533ec12b350413))
* **limits:** tell the truth about account limits ([#196](https://github.com/BlackGad/ps-legion-marketplace/issues/196)) ([8e10789](https://github.com/BlackGad/ps-legion-marketplace/commit/8e10789277438fffd3ea07ede4b14eee232e307a))
* **overseer:** no run is left without a wait ([#195](https://github.com/BlackGad/ps-legion-marketplace/issues/195)) ([51728a2](https://github.com/BlackGad/ps-legion-marketplace/commit/51728a29f8dcfddb393ddecea71320f4a4b94233))


### Documentation

* **agents:** keep tracked GitHub issues in step with the roadmap ([#192](https://github.com/BlackGad/ps-legion-marketplace/issues/192)) ([09ee662](https://github.com/BlackGad/ps-legion-marketplace/commit/09ee6628494457736ea1de850d8508dbd559f48f))

## [0.35.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.34.0...v0.35.0) (2026-12-05)


### Features

* **memory:** remember facts where every tool reads them ([#187](https://github.com/BlackGad/ps-legion-marketplace/issues/187)) ([07dcaf4](https://github.com/BlackGad/ps-legion-marketplace/commit/07dcaf43d5e9a32a244fd7ac29aba6364395b0e1))
* **overseer:** re-plan when work drifts past its expected time ([#189](https://github.com/BlackGad/ps-legion-marketplace/issues/189)) ([b4403ce](https://github.com/BlackGad/ps-legion-marketplace/commit/b4403ce3161a775b7745ede4cc1325fb11ac636b))

## [0.34.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.33.0...v0.34.0) (2026-12-05)


### Features

* dispatch members through one call and collect them with legion wait ([#183](https://github.com/BlackGad/ps-legion-marketplace/issues/183)) ([b3d11c3](https://github.com/BlackGad/ps-legion-marketplace/commit/b3d11c3f88e816fff087e8232138dfe8bafe7f1c))
* **overseer:** one takeover brief and fewer limits checks ([#185](https://github.com/BlackGad/ps-legion-marketplace/issues/185)) ([0de3dcd](https://github.com/BlackGad/ps-legion-marketplace/commit/0de3dcde2e0642583c5363516922f7d2444b9067))


### Documentation

* **readme:** tell why Legion exists and what it gives ([#186](https://github.com/BlackGad/ps-legion-marketplace/issues/186)) ([356a06e](https://github.com/BlackGad/ps-legion-marketplace/commit/356a06e0187c5d998b7b86b86b69eb61c84ef2e3))

## [0.33.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.32.0...v0.33.0) (2026-12-04)


### Features

* transfer Guardians between repositories and give channels ([#181](https://github.com/BlackGad/ps-legion-marketplace/issues/181)) ([97b7499](https://github.com/BlackGad/ps-legion-marketplace/commit/97b7499cc3582b84e5563ec17cdc74dfac645838))


### Fixes

* **channels:** connect current channels on a bare launch and warn the owner on the channel ([#179](https://github.com/BlackGad/ps-legion-marketplace/issues/179)) ([bb97d28](https://github.com/BlackGad/ps-legion-marketplace/commit/bb97d284684ec6bba0042dd74058dbc0226de273))

## [0.32.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.31.2...v0.32.0) (2026-12-03)


### Features

* **channels:** each channel is owned by one Guardian ([#173](https://github.com/BlackGad/ps-legion-marketplace/issues/173)) ([120996e](https://github.com/BlackGad/ps-legion-marketplace/commit/120996ef6153e3d63285e142e68f3a18037af805))
* **overseer:** sweep the backlog when planning and finishing work ([#177](https://github.com/BlackGad/ps-legion-marketplace/issues/177)) ([b82c0f7](https://github.com/BlackGad/ps-legion-marketplace/commit/b82c0f76b300d6a0426bcd74db93acff0b8aed1c))


### Tests

* run the install.ps1 bootstrap tests in pytest ([#176](https://github.com/BlackGad/ps-legion-marketplace/issues/176)) ([f181143](https://github.com/BlackGad/ps-legion-marketplace/commit/f181143816e2d888a76dc2684949cb657093cdf4))

## [0.31.2](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.31.1...v0.31.2) (2026-12-03)


### Fixes

* **update:** show progress and stop a slow self-update check early ([#174](https://github.com/BlackGad/ps-legion-marketplace/issues/174)) ([9fede0e](https://github.com/BlackGad/ps-legion-marketplace/commit/9fede0e21e5959ef2250abccd2c01cb1f008eaf1))

## [0.31.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.31.0...v0.31.1) (2026-12-03)


### Fixes

* **windows:** Guardian menu hint, Terminal relaunch and hidden helper windows ([#171](https://github.com/BlackGad/ps-legion-marketplace/issues/171)) ([daafcc0](https://github.com/BlackGad/ps-legion-marketplace/commit/daafcc0fbda2a7951234f3e53f131be6ac1fde7b))

## [0.31.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.30.0...v0.31.0) (2026-12-03)


### Features

* **overseer:** mark a stop for the owner with a waiting gate ([#169](https://github.com/BlackGad/ps-legion-marketplace/issues/169)) ([e556ab4](https://github.com/BlackGad/ps-legion-marketplace/commit/e556ab4be6e7ce4287106db4ed53fe2a25279c64))

## [0.30.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.29.1...v0.30.0) (2026-12-03)


### Features

* **guardian:** Guardians and launch ([#167](https://github.com/BlackGad/ps-legion-marketplace/issues/167)) ([7d94a79](https://github.com/BlackGad/ps-legion-marketplace/commit/7d94a791a917f4db2e3df28506abbe5462a99463))

## [0.29.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.29.0...v0.29.1) (2026-12-02)


### Fixes

* **lease:** Legion refuses writes from a session without the lease ([#165](https://github.com/BlackGad/ps-legion-marketplace/issues/165)) ([937327d](https://github.com/BlackGad/ps-legion-marketplace/commit/937327dc21d011360025074728e57a033210305b))
* **limits:** warn before the overseer's own limits run out ([#162](https://github.com/BlackGad/ps-legion-marketplace/issues/162)) ([75a1b90](https://github.com/BlackGad/ps-legion-marketplace/commit/75a1b90e8c7c737619d58af0d02791d958d674c8))
* **update:** relaunch with the updated Legion ([#163](https://github.com/BlackGad/ps-legion-marketplace/issues/163)) ([528c21e](https://github.com/BlackGad/ps-legion-marketplace/commit/528c21e13405b08bd3693c0c9d4301dab19026aa))

## [0.29.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.28.0...v0.29.0) (2026-12-01)


### Features

* **method:** Reflect, the fourth closing stage ([#159](https://github.com/BlackGad/ps-legion-marketplace/issues/159)) ([18916a0](https://github.com/BlackGad/ps-legion-marketplace/commit/18916a0e160b650579e148c8de23bd25ef2ca5ca))
* **strategy:** harden methods and track small requests as tasks ([#155](https://github.com/BlackGad/ps-legion-marketplace/issues/155)) ([be211ee](https://github.com/BlackGad/ps-legion-marketplace/commit/be211eeb4ae1dfb0d13ffe1d872af7172d72f4b4))
* **telegram:** set the bot command menu ([#157](https://github.com/BlackGad/ps-legion-marketplace/issues/157)) ([50dd3ce](https://github.com/BlackGad/ps-legion-marketplace/commit/50dd3cef770460eb9f411075cd25154d503c3721))


### Fixes

* align the repository with the legion methods ([#158](https://github.com/BlackGad/ps-legion-marketplace/issues/158)) ([febad83](https://github.com/BlackGad/ps-legion-marketplace/commit/febad83c9f351704564351358434bdac8eac9b8a))
* **lease:** the launched session proves it owns the lease ([#161](https://github.com/BlackGad/ps-legion-marketplace/issues/161)) ([e41ca43](https://github.com/BlackGad/ps-legion-marketplace/commit/e41ca43134c493a6d312e916a011359693ba779b))

## [0.28.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.27.0...v0.28.0) (2026-11-30)


### Features

* **strategy:** goals, milestones and backlog as work items ([#154](https://github.com/BlackGad/ps-legion-marketplace/issues/154)) ([a12814b](https://github.com/BlackGad/ps-legion-marketplace/commit/a12814b24f16f03a8c8b0f257b3e4d234cfbdfb0))


### Documentation

* **skills:** read the lease from status ([#152](https://github.com/BlackGad/ps-legion-marketplace/issues/152)) ([6ae58f9](https://github.com/BlackGad/ps-legion-marketplace/commit/6ae58f9ab06ad9309ff5b7603177799311d14bdd))

## [0.27.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.26.0...v0.27.0) (2026-11-30)


### Features

* **knowledge:** adopt Constructive Dissent and prove every method ([#150](https://github.com/BlackGad/ps-legion-marketplace/issues/150)) ([00c6f91](https://github.com/BlackGad/ps-legion-marketplace/commit/00c6f91064bf9a6b95be6299f0f3d4bdadc529cf))

## [0.26.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.25.0...v0.26.0) (2026-11-29)


### Features

* **knowledge:** ship a legion baseline and adopt it without questions ([#149](https://github.com/BlackGad/ps-legion-marketplace/issues/149)) ([39dde79](https://github.com/BlackGad/ps-legion-marketplace/commit/39dde79e43efd925322383fc84f36eb3da41f2e4))
* **voice:** offline voice skill; Telegram audio in and out ([#146](https://github.com/BlackGad/ps-legion-marketplace/issues/146)) ([d16e48c](https://github.com/BlackGad/ps-legion-marketplace/commit/d16e48c14814306366be10e52eb25bba06c3c323))


### Fixes

* **self-update:** open the relaunch console minimized and unfocused ([#147](https://github.com/BlackGad/ps-legion-marketplace/issues/147)) ([4464da4](https://github.com/BlackGad/ps-legion-marketplace/commit/4464da42da39eec62cdb09cf5f8f41d9bb179808))

## [0.25.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.24.0...v0.25.0) (2026-11-29)


### Features

* bake the process into legion ([#145](https://github.com/BlackGad/ps-legion-marketplace/issues/145)) ([4780e1b](https://github.com/BlackGad/ps-legion-marketplace/commit/4780e1b567ad81550fcc23fe71882f44fabea415))
* **playground:** full usage run with real CLIs ([#143](https://github.com/BlackGad/ps-legion-marketplace/issues/143)) ([b4f5151](https://github.com/BlackGad/ps-legion-marketplace/commit/b4f51519d6ac92fd17052ae38fd045ec1cbb8a99))

## [0.24.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.23.1...v0.24.0) (2026-11-28)


### ⚠ BREAKING CHANGES

* **lifecycle:** Use legion update or legion uninstall [--purge] in place of install mode flags. Install and uninstall use all discovered targets.

### Features

* **lifecycle:** manage legion's lifecycle as one system ([#141](https://github.com/BlackGad/ps-legion-marketplace/issues/141)) ([654d000](https://github.com/BlackGad/ps-legion-marketplace/commit/654d00014a9fab9bb1dc3423f6506b21685152ab))

## [0.23.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.23.0...v0.23.1) (2026-11-28)


### Fixes

* **install:** show bootstrap prompts, progress and result ([#139](https://github.com/BlackGad/ps-legion-marketplace/issues/139)) ([bb815b9](https://github.com/BlackGad/ps-legion-marketplace/commit/bb815b9097df1508104ea94ab73f9b29a772109a))

## [0.23.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.22.0...v0.23.0) (2026-11-28)


### Features

* **install:** install legion as a uv tool ([#136](https://github.com/BlackGad/ps-legion-marketplace/issues/136)) ([46526eb](https://github.com/BlackGad/ps-legion-marketplace/commit/46526eb4fb569880a5fb2f41a0d23397e9795b02))


### Tests

* **mcp:** stabilize limits tests on Windows ([c0e38e4](https://github.com/BlackGad/ps-legion-marketplace/commit/c0e38e43e40f64d47d44f2af08f77b8119764fcb))
* stabilise two flaky Windows tests ([#137](https://github.com/BlackGad/ps-legion-marketplace/issues/137)) ([c0e38e4](https://github.com/BlackGad/ps-legion-marketplace/commit/c0e38e43e40f64d47d44f2af08f77b8119764fcb))

## [0.22.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.21.0...v0.22.0) (2026-11-27)


### Features

* **hook:** list the knowledge hub at session start ([#131](https://github.com/BlackGad/ps-legion-marketplace/issues/131)) ([ae66380](https://github.com/BlackGad/ps-legion-marketplace/commit/ae663802d0f3a0fe5b0d8351df5d315acfb401ab))
* **setup:** put the knowledge hub under git ([#134](https://github.com/BlackGad/ps-legion-marketplace/issues/134)) ([4257878](https://github.com/BlackGad/ps-legion-marketplace/commit/4257878a456765a42c7474729458213f9faceff2))


### Tests

* port repository checks to pytest; one root pyproject.toml ([#133](https://github.com/BlackGad/ps-legion-marketplace/issues/133)) ([109c13e](https://github.com/BlackGad/ps-legion-marketplace/commit/109c13e36809ffc6ebdf074fc1ed52ca88194477))

## [0.21.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.20.0...v0.21.0) (2026-11-27)


### Features

* **setup:** install the llm-wiki knowledge base in every account ([#127](https://github.com/BlackGad/ps-legion-marketplace/issues/127)) ([0e8cf25](https://github.com/BlackGad/ps-legion-marketplace/commit/0e8cf25e0d4b73a150232e72a8f66619a2035996))
* **setup:** prove the knowledge wiki on three systems; turning it off removes it ([#129](https://github.com/BlackGad/ps-legion-marketplace/issues/129)) ([0bd29af](https://github.com/BlackGad/ps-legion-marketplace/commit/0bd29af68e22250e56c3fd22dec718e5e0fcf368))

## [0.20.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.19.0...v0.20.0) (2026-11-27)


### Features

* **limits:** check several accounts in one call, in parallel ([#125](https://github.com/BlackGad/ps-legion-marketplace/issues/125)) ([6f206a0](https://github.com/BlackGad/ps-legion-marketplace/commit/6f206a05152db46428de067c405d89539514ea3f))

## [0.19.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.18.0...v0.19.0) (2026-11-27)


### Features

* **accounts:** launch accounts through legion without per-account shortcuts ([#110](https://github.com/BlackGad/ps-legion-marketplace/issues/110)) ([3716e2d](https://github.com/BlackGad/ps-legion-marketplace/commit/3716e2dd22e0cf01a74a41a7e7be1720f56d80c5))
* **limits:** show how much of each window is left ([#112](https://github.com/BlackGad/ps-legion-marketplace/issues/112)) ([3ebacb1](https://github.com/BlackGad/ps-legion-marketplace/commit/3ebacb1fb206caf7fc067a2f41426494678b131f))


### Fixes

* drop an unreachable raise and two stale doc lines ([#124](https://github.com/BlackGad/ps-legion-marketplace/issues/124)) ([fbc5e14](https://github.com/BlackGad/ps-legion-marketplace/commit/fbc5e1453bb5f169aa6a3ede4e02e76db693bdfc))
* **lease:** find the agent session from Git Bash on Windows ([#107](https://github.com/BlackGad/ps-legion-marketplace/issues/107)) ([3cd257e](https://github.com/BlackGad/ps-legion-marketplace/commit/3cd257ec963841a73dcfc9ca8cae93cfb229ecae))
* **update:** write generated files with the new version ([#108](https://github.com/BlackGad/ps-legion-marketplace/issues/108)) ([a3660da](https://github.com/BlackGad/ps-legion-marketplace/commit/a3660da063effdbc2ed0ccb07cb846364f3f8356))


### Documentation

* describe the bootstrap, update and catalog; drop duplicate account verbs ([#120](https://github.com/BlackGad/ps-legion-marketplace/issues/120)) ([326e974](https://github.com/BlackGad/ps-legion-marketplace/commit/326e9742137e7ca441f6877bba2e13dd13c5e90e))
* one home per rule in the skills; trim the reference to what is true now ([#122](https://github.com/BlackGad/ps-legion-marketplace/issues/122)) ([3f7897d](https://github.com/BlackGad/ps-legion-marketplace/commit/3f7897d87407791fc3def00aed96ddcf63b5cc2d))
* **overseer:** read the owner notes again before each launch and review ([#111](https://github.com/BlackGad/ps-legion-marketplace/issues/111)) ([75473de](https://github.com/BlackGad/ps-legion-marketplace/commit/75473de8f90678d184ea261ee4e4a4712064c47e))


### Refactoring

* **installer:** typed tools catalog; honour registered account commands ([#114](https://github.com/BlackGad/ps-legion-marketplace/issues/114)) ([35d07a8](https://github.com/BlackGad/ps-legion-marketplace/commit/35d07a89cbf4db2610949db55036b6538ec52524))
* **install:** uninstall through the tools' own commands and a system shell delete ([#118](https://github.com/BlackGad/ps-legion-marketplace/issues/118)) ([a3853a1](https://github.com/BlackGad/ps-legion-marketplace/commit/a3853a19d0b86d0fa12c71ba3f6d02aa4d1e00bf))
* **python:** one persisted-file lifecycle; fix installer findings ([#113](https://github.com/BlackGad/ps-legion-marketplace/issues/113)) ([19538b0](https://github.com/BlackGad/ps-legion-marketplace/commit/19538b0341f629f598a3c3750893baa22c64ec98))
* **python:** purification fixes from the milestone 5 review ([#121](https://github.com/BlackGad/ps-legion-marketplace/issues/121)) ([244226a](https://github.com/BlackGad/ps-legion-marketplace/commit/244226a64dec842eb2461741761ade14a38d2a31))
* **python:** trim overseer sessions, dry runs and unread settings ([#119](https://github.com/BlackGad/ps-legion-marketplace/issues/119)) ([d6f5883](https://github.com/BlackGad/ps-legion-marketplace/commit/d6f5883222301d9967ff256a95b6b17cb55a65b9))


### Tests

* drop dead fixtures and duplicate tests; fence sockets in pytest ([#123](https://github.com/BlackGad/ps-legion-marketplace/issues/123)) ([27dca5b](https://github.com/BlackGad/ps-legion-marketplace/commit/27dca5b695fb503e4c2da3a07964748e33b07543))
* **install:** cover the dry-run overseer and the remote bootstrap ([#117](https://github.com/BlackGad/ps-legion-marketplace/issues/117)) ([8277be1](https://github.com/BlackGad/ps-legion-marketplace/commit/8277be156cdf81ed6fa359cb2285d7425c72d544))
* **python:** audit what the plugin and the app copy ship ([#116](https://github.com/BlackGad/ps-legion-marketplace/issues/116)) ([ce75789](https://github.com/BlackGad/ps-legion-marketplace/commit/ce757891069b3ea838ac73a47c247a89d57c13f5))

## [0.18.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.17.0...v0.18.0) (2026-11-26)


### Features

* **hook:** run session startup in the installed environment ([#94](https://github.com/BlackGad/ps-legion-marketplace/issues/94)) ([31fa4da](https://github.com/BlackGad/ps-legion-marketplace/commit/31fa4da8cec27f8dc7fad3f4f2afa05dc7e383d3))
* **mcp:** expose status and limits over stdio ([#89](https://github.com/BlackGad/ps-legion-marketplace/issues/89)) ([26f9ce8](https://github.com/BlackGad/ps-legion-marketplace/commit/26f9ce8c4879cf88dae87145de9ffc565a6b7a01))
* **python:** typed status and limits services with JSON output ([#86](https://github.com/BlackGad/ps-legion-marketplace/issues/86)) ([111b886](https://github.com/BlackGad/ps-legion-marketplace/commit/111b88645b677dd3e4b4de16e2e8641ad89587dd))


### Fixes

* **cli:** list every account for a bare legion limits ([#106](https://github.com/BlackGad/ps-legion-marketplace/issues/106)) ([3e80cbb](https://github.com/BlackGad/ps-legion-marketplace/commit/3e80cbb66e26b637301a5cf7c2199823c3c84912))
* **lease:** never record the Codex app-server as the owner ([#97](https://github.com/BlackGad/ps-legion-marketplace/issues/97)) ([476f10a](https://github.com/BlackGad/ps-legion-marketplace/commit/476f10a9bc0059dbe3a9b04965e4c3190c8bac32))
* **legion:** own pending results through resolution ([#91](https://github.com/BlackGad/ps-legion-marketplace/issues/91)) ([cd2cb9d](https://github.com/BlackGad/ps-legion-marketplace/commit/cd2cb9dcf501434e61f520cc1025bb27a96b351a))
* **mcp:** cancel tool calls at the boundary with psutil ([#98](https://github.com/BlackGad/ps-legion-marketplace/issues/98)) ([0f195ce](https://github.com/BlackGad/ps-legion-marketplace/commit/0f195ce2ae21419020ef613b10d56a30718be7e8))
* **mcp:** register the MCP server where Codex reads it ([#102](https://github.com/BlackGad/ps-legion-marketplace/issues/102)) ([2459764](https://github.com/BlackGad/ps-legion-marketplace/commit/24597645768c3fd34323a1128ceca787c3e3cba4))
* **overseer:** keep watch on pending results per tool ([#96](https://github.com/BlackGad/ps-legion-marketplace/issues/96)) ([2070ab8](https://github.com/BlackGad/ps-legion-marketplace/commit/2070ab8294ea526cd5a75f558c2d077e7db46d50))
* **overseer:** select independent agents by task ([#92](https://github.com/BlackGad/ps-legion-marketplace/issues/92)) ([c4e2a2a](https://github.com/BlackGad/ps-legion-marketplace/commit/c4e2a2a9e6cf44f4a8bebbeb001868b5af68f14b))
* **overseer:** trim routing and Telegram voice rules ([#100](https://github.com/BlackGad/ps-legion-marketplace/issues/100)) ([d377896](https://github.com/BlackGad/ps-legion-marketplace/commit/d37789641db31d756c5dd09eb4bd86da5e5b7406))
* **telegram:** honor owner voice and format ([#93](https://github.com/BlackGad/ps-legion-marketplace/issues/93)) ([0e08c19](https://github.com/BlackGad/ps-legion-marketplace/commit/0e08c197ce237efa606cda27cf5be74ef3867d5c))


### Refactoring

* **python:** group runtime modules by package ([#88](https://github.com/BlackGad/ps-legion-marketplace/issues/88)) ([6b029ac](https://github.com/BlackGad/ps-legion-marketplace/commit/6b029acfe6a3d80c9c568a3eaf084009606e3c92))
* **python:** one home for each generic job ([#105](https://github.com/BlackGad/ps-legion-marketplace/issues/105)) ([8ac472c](https://github.com/BlackGad/ps-legion-marketplace/commit/8ac472c066fc3603173c8efa1411fafe978919f1))
* **python:** use httpx, filelock and click for generic jobs ([#104](https://github.com/BlackGad/ps-legion-marketplace/issues/104)) ([ae2a4a4](https://github.com/BlackGad/ps-legion-marketplace/commit/ae2a4a4d283b6cf0a3e9805b761ac3873adb9e1a))
* **python:** use psutil for process parts and clean the launch environment ([#101](https://github.com/BlackGad/ps-legion-marketplace/issues/101)) ([892a705](https://github.com/BlackGad/ps-legion-marketplace/commit/892a7052f2d6211b74f281e2e4d3c695c1559845))
* **settings:** generate the schema files from the models ([#103](https://github.com/BlackGad/ps-legion-marketplace/issues/103)) ([27ff5df](https://github.com/BlackGad/ps-legion-marketplace/commit/27ff5dfb50fd0d922a8f5774b6942d06cd7c3259))


### Tests

* **integration:** prove the first update from 0.17.0 ([#99](https://github.com/BlackGad/ps-legion-marketplace/issues/99)) ([7e54cc6](https://github.com/BlackGad/ps-legion-marketplace/commit/7e54cc6f990b93849bd4fc9d2b62143f897cc67b))
* **python:** fence the real user PATH in every test ([#95](https://github.com/BlackGad/ps-legion-marketplace/issues/95)) ([a4028ce](https://github.com/BlackGad/ps-legion-marketplace/commit/a4028ce7c5f71004210990477236dc96f702b22d))

## [0.17.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.16.0...v0.17.0) (2026-11-25)


### Features

* **python:** setup and add in Python ([#82](https://github.com/BlackGad/ps-legion-marketplace/issues/82)) ([0989a8c](https://github.com/BlackGad/ps-legion-marketplace/commit/0989a8c63d855eeb80c0a2730739824bb9ef21fe))
* **python:** the installer lifecycle in Python ([#80](https://github.com/BlackGad/ps-legion-marketplace/issues/80)) ([d970044](https://github.com/BlackGad/ps-legion-marketplace/commit/d97004428ced416b13ab5850cec3bbe1dd2dc31e))
* **python:** the overseer launch in Python ([#78](https://github.com/BlackGad/ps-legion-marketplace/issues/78)) ([a91899b](https://github.com/BlackGad/ps-legion-marketplace/commit/a91899bdd5f0dcafd1a9cbdf45490bcaf901050d))
* **python:** tool installs in Python ([#77](https://github.com/BlackGad/ps-legion-marketplace/issues/77)) ([5217d8f](https://github.com/BlackGad/ps-legion-marketplace/commit/5217d8f24d35f5d7481f842210140a0662adac4a))


### Fixes

* **install:** resolve milestone four release findings ([#85](https://github.com/BlackGad/ps-legion-marketplace/issues/85)) ([55704fd](https://github.com/BlackGad/ps-legion-marketplace/commit/55704fdbc2d0fda5e0d3f4ddc42edfa66ca09c1f))
* **lease:** keep a same-tick parent in the process chain ([#81](https://github.com/BlackGad/ps-legion-marketplace/issues/81)) ([30e9a0a](https://github.com/BlackGad/ps-legion-marketplace/commit/30e9a0a05e6265a6e16ca2e172c9d0f8f672b52e))
* **lease:** skip the legion launcher when finding the session ([#75](https://github.com/BlackGad/ps-legion-marketplace/issues/75)) ([cd8585c](https://github.com/BlackGad/ps-legion-marketplace/commit/cd8585cf1cf28cd651637f997f18345ea4fc3381))


### Tests

* **integration:** the integration runner in Python ([#83](https://github.com/BlackGad/ps-legion-marketplace/issues/83)) ([252779a](https://github.com/BlackGad/ps-legion-marketplace/commit/252779a73ec276699fad6c207f16ecf93bd65fcb))
* tolerate same-tick process starts in the chain test ([30e9a0a](https://github.com/BlackGad/ps-legion-marketplace/commit/30e9a0a05e6265a6e16ca2e172c9d0f8f672b52e))

## [0.16.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.15.0...v0.16.0) (2026-11-24)


### Features

* **python:** accounts and launchers in Python ([#69](https://github.com/BlackGad/ps-legion-marketplace/issues/69)) ([b0746d1](https://github.com/BlackGad/ps-legion-marketplace/commit/b0746d19a38a82d304e9ab00a000b136f8d4b581))
* **python:** channels in Python ([#65](https://github.com/BlackGad/ps-legion-marketplace/issues/65)) ([ea156e0](https://github.com/BlackGad/ps-legion-marketplace/commit/ea156e0cdfa77e94626bbcd9dbeac5e4df31e918))
* **python:** footprints and settings core ([#67](https://github.com/BlackGad/ps-legion-marketplace/issues/67)) ([c19597e](https://github.com/BlackGad/ps-legion-marketplace/commit/c19597eb9e8a8257f6d83905f0d01c284d1ef1fb))
* **python:** Foundry accounts and runner in Python ([#70](https://github.com/BlackGad/ps-legion-marketplace/issues/70)) ([982c3e4](https://github.com/BlackGad/ps-legion-marketplace/commit/982c3e40b07ff5ad21b42385f5d76f2f8780547f))
* **python:** refresh and app lifecycle in Python ([#71](https://github.com/BlackGad/ps-legion-marketplace/issues/71)) ([23d1190](https://github.com/BlackGad/ps-legion-marketplace/commit/23d11907e9a9ca77b399af8661369bbc1b0c9aef))
* **python:** repository setup in Python ([#64](https://github.com/BlackGad/ps-legion-marketplace/issues/64)) ([1cc335e](https://github.com/BlackGad/ps-legion-marketplace/commit/1cc335e84a340eb372903fdf24b27eaf7add089e))


### Fixes

* milestone 3 end-review fixes ([#74](https://github.com/BlackGad/ps-legion-marketplace/issues/74)) ([9fc61dc](https://github.com/BlackGad/ps-legion-marketplace/commit/9fc61dc9fa61eaa73de2f82ad6227a783df32a19))


### Refactoring

* overseer and setup use Python validate and lease ([#72](https://github.com/BlackGad/ps-legion-marketplace/issues/72)) ([7fc506c](https://github.com/BlackGad/ps-legion-marketplace/commit/7fc506c2d24f41f8ece0e6739c81e2ccdce7cde6))


### Tests

* fence Git config for every Python test ([#68](https://github.com/BlackGad/ps-legion-marketplace/issues/68)) ([bc55d86](https://github.com/BlackGad/ps-legion-marketplace/commit/bc55d865c54f90054252395b3755e7c9820de69f))
* **integration:** milestone 3 verbs without pwsh ([#73](https://github.com/BlackGad/ps-legion-marketplace/issues/73)) ([b252925](https://github.com/BlackGad/ps-legion-marketplace/commit/b252925202d95be012b1b4f5abc095ed4c262439))

## [0.15.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.14.0...v0.15.0) (2026-11-24)


### Features

* **hooks:** start sessions without PowerShell ([#53](https://github.com/BlackGad/ps-legion-marketplace/issues/53)) ([082253b](https://github.com/BlackGad/ps-legion-marketplace/commit/082253b8ac9799fe0efbdf60299c68fcaec8f2c3))
* **python:** check for legion updates in Python ([#52](https://github.com/BlackGad/ps-legion-marketplace/issues/52)) ([45041dc](https://github.com/BlackGad/ps-legion-marketplace/commit/45041dccc56525bf25244b2e758f7fb5eabf9a48))
* **python:** read account limits in Python ([#56](https://github.com/BlackGad/ps-legion-marketplace/issues/56)) ([6b6be55](https://github.com/BlackGad/ps-legion-marketplace/commit/6b6be5558cb3471981e7626b844aa7d227412189))
* **python:** show legion status in Python ([#55](https://github.com/BlackGad/ps-legion-marketplace/issues/55)) ([f00157b](https://github.com/BlackGad/ps-legion-marketplace/commit/f00157b2c4e740dba57fc5a502bd8dfd3c1edd96))
* **python:** take and release the overseer lease in Python ([#51](https://github.com/BlackGad/ps-legion-marketplace/issues/51)) ([bc2cc84](https://github.com/BlackGad/ps-legion-marketplace/commit/bc2cc84b698bb1511b4e0202e3812643ca904381))


### Fixes

* close milestone 2 review findings on test fences and wording ([#57](https://github.com/BlackGad/ps-legion-marketplace/issues/57)) ([8858f83](https://github.com/BlackGad/ps-legion-marketplace/commit/8858f83a25329686cd02c059c3fbc6ed9cdc4fbd))
* close milestone 2 third review findings ([#62](https://github.com/BlackGad/ps-legion-marketplace/issues/62)) ([e5e68dd](https://github.com/BlackGad/ps-legion-marketplace/commit/e5e68ddf5a84a8170bfe56a944c589fcce1bed3e))
* **overseer:** say when a channel's bot folder or token is missing ([#54](https://github.com/BlackGad/ps-legion-marketplace/issues/54)) ([9505b2a](https://github.com/BlackGad/ps-legion-marketplace/commit/9505b2a9a48f3c3fa17510847f1fbb96bc0b4dbc))
* **python:** close milestone 2 review findings on process, lease and cache robustness ([#58](https://github.com/BlackGad/ps-legion-marketplace/issues/58)) ([2945179](https://github.com/BlackGad/ps-legion-marketplace/commit/2945179cef347ed7f6026816f7edd5fb6565875b))
* **python:** close milestone 2 second review findings on lease, nudge and update ([#60](https://github.com/BlackGad/ps-legion-marketplace/issues/60)) ([bdf312c](https://github.com/BlackGad/ps-legion-marketplace/commit/bdf312c5969c900a3c871da4a850a17d6067f52b))
* **tests:** keep tests out of the real user PATH ([#49](https://github.com/BlackGad/ps-legion-marketplace/issues/49)) ([ba7af00](https://github.com/BlackGad/ps-legion-marketplace/commit/ba7af007ca8cd66c41f69b4d705a8abad2571be3))

## [0.14.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.13.1...v0.14.0) (2026-11-23)


### ⚠ BREAKING CHANGES

* **python:** rename the CLI to legion and parse arguments with Click ([#45](https://github.com/BlackGad/ps-legion-marketplace/issues/45))

### Features

* **python:** rename the CLI to legion and parse arguments with Click ([#45](https://github.com/BlackGad/ps-legion-marketplace/issues/45)) ([65f8951](https://github.com/BlackGad/ps-legion-marketplace/commit/65f8951383063408bb5ca4575b12631acb8b47e3))
* **python:** validate settings in Python with typed pydantic models ([#48](https://github.com/BlackGad/ps-legion-marketplace/issues/48)) ([51583c5](https://github.com/BlackGad/ps-legion-marketplace/commit/51583c5fad83705dc7a1a31e7887b4fbc0f2f64f))
* run the legion command from the Python app in the legion folder ([#47](https://github.com/BlackGad/ps-legion-marketplace/issues/47)) ([ad39f52](https://github.com/BlackGad/ps-legion-marketplace/commit/ad39f520b5978bbd37789ca03481c30c0ed7a219))

## [0.13.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.13.0...v0.13.1) (2026-11-23)


### Fixes

* **overseer:** keep a Codex overseer on Telegram reachable ([#43](https://github.com/BlackGad/ps-legion-marketplace/issues/43)) ([bff29a4](https://github.com/BlackGad/ps-legion-marketplace/commit/bff29a44b9f9f7f56b677c1f0517187646a8e40d))

## [0.13.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.12.0...v0.13.0) (2026-11-23)


### Features

* **inbox:** add repository overseer messages ([#40](https://github.com/BlackGad/ps-legion-marketplace/issues/40)) ([65f2e4d](https://github.com/BlackGad/ps-legion-marketplace/commit/65f2e4d9bc8b07cc93058275b6241426bec2984c))
* **python:** add uv project and CLI bridge ([#37](https://github.com/BlackGad/ps-legion-marketplace/issues/37)) ([c32bb95](https://github.com/BlackGad/ps-legion-marketplace/commit/c32bb95374a12ab34360471f403b572ecc215845))
* **telegram:** give each overseer its own bot ([#38](https://github.com/BlackGad/ps-legion-marketplace/issues/38)) ([3b52015](https://github.com/BlackGad/ps-legion-marketplace/commit/3b5201524e1a52bd624fedb423917719925471a2))
* **telegram:** run Telegram on Codex through a bridge and send script ([#41](https://github.com/BlackGad/ps-legion-marketplace/issues/41)) ([cf439d2](https://github.com/BlackGad/ps-legion-marketplace/commit/cf439d24fda9e2be69ad75276fb27a854282c506))


### Fixes

* **ci:** pass the token to the report timing step ([#42](https://github.com/BlackGad/ps-legion-marketplace/issues/42)) ([664ffbf](https://github.com/BlackGad/ps-legion-marketplace/commit/664ffbf89ec5cad67d74b14d42d4d35f210708e3))

## [0.12.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.11.0...v0.12.0) (2026-11-22)


### Features

* **bin:** one limits command for every tool ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** one-line install for macOS and Linux that sets up PowerShell 7 ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** uninstall and purge from a footprint index ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **setup:** add legion to the shell profile PATH on macOS and Linux ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))


### Fixes

* **install:** PowerShell 7.4 is the minimum ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** record only what legion adds and ask before recording it ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** refuse a linked ~/.legion/bin and stop purge when records changed after its preview ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** remove the owner command when its last target is uninstalled ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **limits:** limit checks no longer load the current repository's settings and hooks ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))


### Documentation

* **overseer:** three rules at the top of the checklist ([e054896](https://github.com/BlackGad/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))

## [0.11.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.10.0...v0.11.0) (2026-11-21)


### Features

* **hooks:** warn when a bound channel is not connected ([#33](https://github.com/BlackGad/ps-legion-marketplace/issues/33)) ([df0fc29](https://github.com/BlackGad/ps-legion-marketplace/commit/df0fc2903acd67896707a68b969499c580367ffe))
* **setup:** allow the overseer to start legion members in Claude ([#31](https://github.com/BlackGad/ps-legion-marketplace/issues/31)) ([f323f76](https://github.com/BlackGad/ps-legion-marketplace/commit/f323f766b88a71774df100cd6a937fbb4bfeab1e))


### Fixes

* **ci:** pass the source fallback only on a direct main push ([#34](https://github.com/BlackGad/ps-legion-marketplace/issues/34)) ([b81f52c](https://github.com/BlackGad/ps-legion-marketplace/commit/b81f52c867e2ea861c425f8ecded83cba0e3598c))
* point links and defaults to ps-legion-marketplace ([#30](https://github.com/BlackGad/ps-legion-marketplace/issues/30)) ([258fb6f](https://github.com/BlackGad/ps-legion-marketplace/commit/258fb6fe23c5373a1a222df99044d4cee57f3600))

## [0.10.0](https://github.com/BlackGad/ps-ai-marketplace/compare/v0.9.0...v0.10.0) (2026-11-21)


### ⚠ BREAKING CHANGES

* uninstall the previous plugin before installing legion@ps-legion-marketplace. No plugin migration is provided.

### Features

* rename ps-ai to legion ([#28](https://github.com/BlackGad/ps-ai-marketplace/issues/28)) ([92aedc5](https://github.com/BlackGad/ps-ai-marketplace/commit/92aedc50a9553ebc67e834e27ece664aadd87b54))

## [0.9.0](https://github.com/BlackGad/ps-ai-marketplace/compare/v0.8.0...v0.9.0) (2026-11-21)


### Features

* **install:** add uninstall purge that removes every ps-ai trace ([#27](https://github.com/BlackGad/ps-ai-marketplace/issues/27)) ([cd40a91](https://github.com/BlackGad/ps-ai-marketplace/commit/cd40a91dd47d5f9ade37e45a93919045ae8f9de7))


### Fixes

* **install:** keep account launchers across reinstall ([#25](https://github.com/BlackGad/ps-ai-marketplace/issues/25)) ([dd1f1e2](https://github.com/BlackGad/ps-ai-marketplace/commit/dd1f1e24ff3b8bec7902c00fb609f3ddbf22a5e6))

## [0.8.0](https://github.com/BlackGad/ps-ai-marketplace/compare/v0.7.0...v0.8.0) (2026-11-21)


### Features

* easy install, update, uninstall and overseer restore ([#24](https://github.com/BlackGad/ps-ai-marketplace/issues/24)) ([1fb9fcd](https://github.com/BlackGad/ps-ai-marketplace/commit/1fb9fcd7129b53b10026fe5c1691b2d5c0364176))


### Documentation

* add release summary to the GitHub Release, not the release pull request ([#22](https://github.com/BlackGad/ps-ai-marketplace/issues/22)) ([ede19d2](https://github.com/BlackGad/ps-ai-marketplace/commit/ede19d2ab4640d26d27d9ca5c694003463986a92))

## [0.7.0](https://github.com/BlackGad/ps-ai-marketplace/compare/v0.6.0...v0.7.0) (2026-11-20)


### Features

* releases, CI and integration runs ([#17](https://github.com/BlackGad/ps-ai-marketplace/issues/17)) ([8bdb409](https://github.com/BlackGad/ps-ai-marketplace/commit/8bdb4096a868b75dc9350f691a603083fc4f4134))
* **skills:** confirm channel requests with a reaction ([#16](https://github.com/BlackGad/ps-ai-marketplace/issues/16)) ([b5ef24b](https://github.com/BlackGad/ps-ai-marketplace/commit/b5ef24b40c37a33ed6d82d11bdb2cf9bfccb985a))


### Fixes

* **claude:** legion runs never start channel plugins ([#18](https://github.com/BlackGad/ps-ai-marketplace/issues/18)) ([dbbd838](https://github.com/BlackGad/ps-ai-marketplace/commit/dbbd838093edde9ff72af2fc1c98aef44fc31870))
