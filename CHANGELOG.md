# Changelog

## [0.50.0](https://github.com/lewk2/ps-legion-marketplace/compare/v0.49.1...v0.50.0) (2026-12-19)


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
* **activity:** log dispatch collection and abandonment ([#396](https://github.com/lewk2/ps-legion-marketplace/issues/396)) ([3b11e73](https://github.com/lewk2/ps-legion-marketplace/commit/3b11e73fe50f12253b9fd82b461288a4b2acf221))
* **activity:** log dispatch start, dispatch close and saved notes ([#394](https://github.com/lewk2/ps-legion-marketplace/issues/394)) ([a51383a](https://github.com/lewk2/ps-legion-marketplace/commit/a51383af585c9b929d4c767488685e8207e5ec8c))
* bake the process into legion ([#145](https://github.com/lewk2/ps-legion-marketplace/issues/145)) ([4780e1b](https://github.com/lewk2/ps-legion-marketplace/commit/4780e1b567ad81550fcc23fe71882f44fabea415))
* **bin:** one limits command for every tool ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **channels:** each channel is owned by one Guardian ([#173](https://github.com/lewk2/ps-legion-marketplace/issues/173)) ([120996e](https://github.com/lewk2/ps-legion-marketplace/commit/120996ef6153e3d63285e142e68f3a18037af805))
* **channels:** remember Codex threads per repository and Guardian ([#403](https://github.com/lewk2/ps-legion-marketplace/issues/403)) ([5a71b34](https://github.com/lewk2/ps-legion-marketplace/commit/5a71b344be5bdc851760cfe0eb69dc24cd4b4ff6))
* **cli:** JSON answers for update --check, container info and channel check ([#420](https://github.com/lewk2/ps-legion-marketplace/issues/420)) ([2afa5e1](https://github.com/lewk2/ps-legion-marketplace/commit/2afa5e15a0ba191290651941c7b434964cb703e1))
* **cli:** one JSON answer shape for --json reads ([#414](https://github.com/lewk2/ps-legion-marketplace/issues/414)) ([c70e48e](https://github.com/lewk2/ps-legion-marketplace/commit/c70e48e75e1a928d8bf34bb2b8bbe88643f8bc13))
* **container:** admit Copilot in containers ([#331](https://github.com/lewk2/ps-legion-marketplace/issues/331)) ([00e6c92](https://github.com/lewk2/ps-legion-marketplace/commit/00e6c92e9005f6b445530f4877bd6459671321f8))
* **container:** container environments ([#215](https://github.com/lewk2/ps-legion-marketplace/issues/215)) ([0ebc356](https://github.com/lewk2/ps-legion-marketplace/commit/0ebc356cca6cb2df072ee1acd93f963495a36c98))
* **container:** Copilot image ([#325](https://github.com/lewk2/ps-legion-marketplace/issues/325)) ([f3662ea](https://github.com/lewk2/ps-legion-marketplace/commit/f3662eadb90e95cc542a5d96e137e516d62e817b))
* **context:** build the pack file ([#282](https://github.com/lewk2/ps-legion-marketplace/issues/282)) ([6893fee](https://github.com/lewk2/ps-legion-marketplace/commit/6893fee763388c7806a988c5a4639505e571cd98))
* **context:** deliver the pack at session start and lease take ([#285](https://github.com/lewk2/ps-legion-marketplace/issues/285)) ([04cce1b](https://github.com/lewk2/ps-legion-marketplace/commit/04cce1b6c7838853bc20837c8759d4c56f0012e0))
* **context:** refresh Guardian context without taking ownership ([#406](https://github.com/lewk2/ps-legion-marketplace/issues/406)) ([5113949](https://github.com/lewk2/ps-legion-marketplace/commit/5113949f6f6f402a28655a272295dc5a0de4288b))
* **context:** serve Guardian context and durable choices through MCP ([#433](https://github.com/lewk2/ps-legion-marketplace/issues/433)) ([972790b](https://github.com/lewk2/ps-legion-marketplace/commit/972790bccb9e466e704956702dfe5135421b7265))
* **copilot:** login check and identity pin ([#323](https://github.com/lewk2/ps-legion-marketplace/issues/323)) ([89162cb](https://github.com/lewk2/ps-legion-marketplace/commit/89162cb69ef55935b6796c02fb50f3d46e3da9d2))
* **copilot:** name and reopen the exact session locally ([#329](https://github.com/lewk2/ps-legion-marketplace/issues/329)) ([8730c66](https://github.com/lewk2/ps-legion-marketplace/commit/8730c6631278ea2b7b4c31fdf41b59edf3ec747f))
* **copilot:** require CLI 1.0.125 and filter the environment ([#322](https://github.com/lewk2/ps-legion-marketplace/issues/322)) ([4c18d21](https://github.com/lewk2/ps-legion-marketplace/commit/4c18d21408eda0b79a84ef0dc9fa98a6456e7215))
* dispatch members through one call and collect them with legion wait ([#183](https://github.com/lewk2/ps-legion-marketplace/issues/183)) ([b3d11c3](https://github.com/lewk2/ps-legion-marketplace/commit/b3d11c3f88e816fff087e8232138dfe8bafe7f1c))
* **dispatch:** collect results through MCP and update recovery commands ([#434](https://github.com/lewk2/ps-legion-marketplace/issues/434)) ([8a57806](https://github.com/lewk2/ps-legion-marketplace/commit/8a5780606906a52d2260f8bda9b172e175537a3b))
* **dispatch:** Contained security level for members ([#193](https://github.com/lewk2/ps-legion-marketplace/issues/193)) ([76b6acd](https://github.com/lewk2/ps-legion-marketplace/commit/76b6acdbba51fd5039b67a7cb10f2de370055e9b))
* **dispatch:** group start progress and close under one tool ([#429](https://github.com/lewk2/ps-legion-marketplace/issues/429)) ([800abe0](https://github.com/lewk2/ps-legion-marketplace/commit/800abe0d74b9548d99cf68b23a2ce49c1881e326))
* **dispatch:** let any repository Guardian settle a run ([#405](https://github.com/lewk2/ps-legion-marketplace/issues/405)) ([74f4069](https://github.com/lewk2/ps-legion-marketplace/commit/74f4069b3531866f6d1d15fa8dfba3d4e9389619))
* **dispatch:** let contained members use the project's own toolchain ([#197](https://github.com/lewk2/ps-legion-marketplace/issues/197)) ([9fbd723](https://github.com/lewk2/ps-legion-marketplace/commit/9fbd723fe64e70dd32c493f56e533ec12b350413))
* **dispatch:** one run lifecycle for every mode ([#206](https://github.com/lewk2/ps-legion-marketplace/issues/206)) ([2da31c1](https://github.com/lewk2/ps-legion-marketplace/commit/2da31c1f0cbe4f09dc0fee4c4d0c3cf9657194a4))
* **dispatch:** put the member pack in the staged brief ([#284](https://github.com/lewk2/ps-legion-marketplace/issues/284)) ([5b787c6](https://github.com/lewk2/ps-legion-marketplace/commit/5b787c67d1bc2499b2daa4162ba6c0af7566e331))
* **dispatch:** record each run's intent ([#235](https://github.com/lewk2/ps-legion-marketplace/issues/235)) ([1a9a7f5](https://github.com/lewk2/ps-legion-marketplace/commit/1a9a7f5458f4858576d37919971fa1fe8da2d852))
* **dispatch:** refuse a second dispatch for a task that is taken ([#398](https://github.com/lewk2/ps-legion-marketplace/issues/398)) ([78f8ae4](https://github.com/lewk2/ps-legion-marketplace/commit/78f8ae40f9f4a1057b2fab405d13ea8a2bc750fd))
* **dispatch:** refuse tools without the member role ([#385](https://github.com/lewk2/ps-legion-marketplace/issues/385)) ([c0ae418](https://github.com/lewk2/ps-legion-marketplace/commit/c0ae418df91280bdaa8fd926f84a62f0e88a1c77))
* **dispatch:** review creates its own checkout ([#305](https://github.com/lewk2/ps-legion-marketplace/issues/305)) ([627208d](https://github.com/lewk2/ps-legion-marketplace/commit/627208d6ce0988f95eac22144b54422c398dc74e))
* **dispatch:** run members on a remote worker over SSH ([#204](https://github.com/lewk2/ps-legion-marketplace/issues/204)) ([5d31b68](https://github.com/lewk2/ps-legion-marketplace/commit/5d31b6855500185c4df6c54ba83be6770082cd47))
* **dispatch:** send attachments with the brief ([#198](https://github.com/lewk2/ps-legion-marketplace/issues/198)) ([2e23904](https://github.com/lewk2/ps-legion-marketplace/commit/2e2390499619cc930e27bfdf07518efbe78223fd))
* easy install, update, uninstall and overseer restore ([#24](https://github.com/lewk2/ps-legion-marketplace/issues/24)) ([1fb9fcd](https://github.com/lewk2/ps-legion-marketplace/commit/1fb9fcd7129b53b10026fe5c1691b2d5c0364176))
* **goals:** move items by id and revision ([#299](https://github.com/lewk2/ps-legion-marketplace/issues/299)) ([f7f0e01](https://github.com/lewk2/ps-legion-marketplace/commit/f7f0e0100484d8d6d043292afc69719374f7dcd8))
* **goals:** move planned work straight to done ([#307](https://github.com/lewk2/ps-legion-marketplace/issues/307)) ([c8a7bef](https://github.com/lewk2/ps-legion-marketplace/commit/c8a7bef443547a1022eb9d4902e7009b1291bb2b))
* **guardian:** Guardians and launch ([#167](https://github.com/lewk2/ps-legion-marketplace/issues/167)) ([7d94a79](https://github.com/lewk2/ps-legion-marketplace/commit/7d94a791a917f4db2e3df28506abbe5462a99463))
* **handoff:** give each Guardian its own handoff file ([#397](https://github.com/lewk2/ps-legion-marketplace/issues/397)) ([2f5268f](https://github.com/lewk2/ps-legion-marketplace/commit/2f5268f206d58505b9836dd9cfdd088aa642f917))
* **handoff:** keep the milestone stage through takeover and give the Judge one verdict line ([#228](https://github.com/lewk2/ps-legion-marketplace/issues/228)) ([b238569](https://github.com/lewk2/ps-legion-marketplace/commit/b238569d43c5bf0e6feaa896651ada58ce527f94))
* **hook:** list the knowledge hub at session start ([#131](https://github.com/lewk2/ps-legion-marketplace/issues/131)) ([ae66380](https://github.com/lewk2/ps-legion-marketplace/commit/ae663802d0f3a0fe5b0d8351df5d315acfb401ab))
* **hook:** run session startup in the installed environment ([#94](https://github.com/lewk2/ps-legion-marketplace/issues/94)) ([31fa4da](https://github.com/lewk2/ps-legion-marketplace/commit/31fa4da8cec27f8dc7fad3f4f2afa05dc7e383d3))
* **hooks:** generate native startup files from skill templates ([#351](https://github.com/lewk2/ps-legion-marketplace/issues/351)) ([fad2713](https://github.com/lewk2/ps-legion-marketplace/commit/fad2713bcb48681b05dd3c14752721907dd3c376))
* **hooks:** start sessions without PowerShell ([#53](https://github.com/lewk2/ps-legion-marketplace/issues/53)) ([082253b](https://github.com/lewk2/ps-legion-marketplace/commit/082253b8ac9799fe0efbdf60299c68fcaec8f2c3))
* **hooks:** warn when a bound channel is not connected ([#33](https://github.com/lewk2/ps-legion-marketplace/issues/33)) ([df0fc29](https://github.com/lewk2/ps-legion-marketplace/commit/df0fc2903acd67896707a68b969499c580367ffe))
* **inbox:** add repository overseer messages ([#40](https://github.com/lewk2/ps-legion-marketplace/issues/40)) ([65f2e4d](https://github.com/lewk2/ps-legion-marketplace/commit/65f2e4d9bc8b07cc93058275b6241426bec2984c))
* **inbox:** give each Guardian its own inbox ([#399](https://github.com/lewk2/ps-legion-marketplace/issues/399)) ([627363b](https://github.com/lewk2/ps-legion-marketplace/commit/627363b4d17213a36aa6fd6a61149094ab97e628))
* **install:** add uninstall purge that removes every ps-ai trace ([#27](https://github.com/lewk2/ps-legion-marketplace/issues/27)) ([cd40a91](https://github.com/lewk2/ps-legion-marketplace/commit/cd40a91dd47d5f9ade37e45a93919045ae8f9de7))
* **install:** install legion as a uv tool ([#136](https://github.com/lewk2/ps-legion-marketplace/issues/136)) ([46526eb](https://github.com/lewk2/ps-legion-marketplace/commit/46526eb4fb569880a5fb2f41a0d23397e9795b02))
* **install:** one-line install for macOS and Linux that sets up PowerShell 7 ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** uninstall and purge from a footprint index ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **knowledge:** adopt Constructive Dissent and prove every method ([#150](https://github.com/lewk2/ps-legion-marketplace/issues/150)) ([00c6f91](https://github.com/lewk2/ps-legion-marketplace/commit/00c6f91064bf9a6b95be6299f0f3d4bdadc529cf))
* **knowledge:** ship a legion baseline and adopt it without questions ([#149](https://github.com/lewk2/ps-legion-marketplace/issues/149)) ([39dde79](https://github.com/lewk2/ps-legion-marketplace/commit/39dde79e43efd925322383fc84f36eb3da41f2e4))
* **launcher:** offer only accounts that can oversee ([#386](https://github.com/lewk2/ps-legion-marketplace/issues/386)) ([6a5d295](https://github.com/lewk2/ps-legion-marketplace/commit/6a5d2955e72da38aca1e26e7f87a9faa8e626174))
* **lifecycle:** manage legion's lifecycle as one system ([#141](https://github.com/lewk2/ps-legion-marketplace/issues/141)) ([654d000](https://github.com/lewk2/ps-legion-marketplace/commit/654d00014a9fab9bb1dc3423f6506b21685152ab))
* **limits:** check several accounts in one call, in parallel ([#125](https://github.com/lewk2/ps-legion-marketplace/issues/125)) ([6f206a0](https://github.com/lewk2/ps-legion-marketplace/commit/6f206a05152db46428de067c405d89539514ea3f))
* **limits:** read live limits like each tool's usage screen ([#205](https://github.com/lewk2/ps-legion-marketplace/issues/205)) ([22e3412](https://github.com/lewk2/ps-legion-marketplace/commit/22e3412d0ae144b1b6b4218c819f3e26e8b8cc63))
* **limits:** show how much of each window is left ([#112](https://github.com/lewk2/ps-legion-marketplace/issues/112)) ([3ebacb1](https://github.com/lewk2/ps-legion-marketplace/commit/3ebacb1fb206caf7fc067a2f41426494678b131f))
* **limits:** show limits as bars by default ([#247](https://github.com/lewk2/ps-legion-marketplace/issues/247)) ([f064f2f](https://github.com/lewk2/ps-legion-marketplace/commit/f064f2fd333d0bc40de99d50ff08d5cdffc315a4))
* **limits:** show limits on dispatch close and in the takeover brief ([#283](https://github.com/lewk2/ps-legion-marketplace/issues/283)) ([4e42863](https://github.com/lewk2/ps-legion-marketplace/commit/4e4286374c82a745b5092bf51318b02e8c7fd406))
* **limits:** show paid and included usage ([#223](https://github.com/lewk2/ps-legion-marketplace/issues/223)) ([0e912bf](https://github.com/lewk2/ps-legion-marketplace/commit/0e912bfea2bfdd72b84972ca3256a46db021473a))
* **limits:** tell the truth about account limits ([#196](https://github.com/lewk2/ps-legion-marketplace/issues/196)) ([8e10789](https://github.com/lewk2/ps-legion-marketplace/commit/8e10789277438fffd3ea07ede4b14eee232e307a))
* **mcp:** call any MCP tool from the shell ([#419](https://github.com/lewk2/ps-legion-marketplace/issues/419)) ([2f905dc](https://github.com/lewk2/ps-legion-marketplace/commit/2f905dcb88ff596fc9636d86b56bb662a45aa5fc))
* **mcp:** expose status and limits over stdio ([#89](https://github.com/lewk2/ps-legion-marketplace/issues/89)) ([26f9ce8](https://github.com/lewk2/ps-legion-marketplace/commit/26f9ce8c4879cf88dae87145de9ffc565a6b7a01))
* **mcp:** page both status views ([#430](https://github.com/lewk2/ps-legion-marketplace/issues/430)) ([34eca1f](https://github.com/lewk2/ps-legion-marketplace/commit/34eca1fd25645c26d16dc7807ee430c69f7bfd5f))
* **mcp:** page strategy reads from saved renderings ([#427](https://github.com/lewk2/ps-legion-marketplace/issues/427)) ([8c17d3a](https://github.com/lewk2/ps-legion-marketplace/commit/8c17d3a1440a1fb8b70d22bc339cd7d04ee1b9d8))
* **mcp:** serve paged activity without a shell twin ([#432](https://github.com/lewk2/ps-legion-marketplace/issues/432)) ([066aa7b](https://github.com/lewk2/ps-legion-marketplace/commit/066aa7bb103357cf873c78e39118e72a17e8cf57))
* **mcp:** serve takeover through the status view ([#426](https://github.com/lewk2/ps-legion-marketplace/issues/426)) ([83b85b7](https://github.com/lewk2/ps-legion-marketplace/commit/83b85b754c1f1218818a97f4aeb072b2732fcb4e))
* **mcp:** show the title limit in the goals schema ([#303](https://github.com/lewk2/ps-legion-marketplace/issues/303)) ([8b4af83](https://github.com/lewk2/ps-legion-marketplace/commit/8b4af83194baf6bfe270dc8009a81465ac883fe3))
* **memory:** remember facts where every tool reads them ([#187](https://github.com/lewk2/ps-legion-marketplace/issues/187)) ([07dcaf4](https://github.com/lewk2/ps-legion-marketplace/commit/07dcaf43d5e9a32a244fd7ac29aba6364395b0e1))
* **method:** Reflect, the fourth closing stage ([#159](https://github.com/lewk2/ps-legion-marketplace/issues/159)) ([18916a0](https://github.com/lewk2/ps-legion-marketplace/commit/18916a0e160b650579e148c8de23bd25ef2ca5ca))
* **overseer:** align plans with the design specs ([#424](https://github.com/lewk2/ps-legion-marketplace/issues/424)) ([9d59603](https://github.com/lewk2/ps-legion-marketplace/commit/9d596038f9e8f05923f531791631965b92a3ae4f))
* **overseer:** allow several Guardians in one repository ([#409](https://github.com/lewk2/ps-legion-marketplace/issues/409)) ([eecb39d](https://github.com/lewk2/ps-legion-marketplace/commit/eecb39d5c6f31633021c72d5eb50c64670211804))
* **overseer:** mark a stop for the owner with a waiting gate ([#169](https://github.com/lewk2/ps-legion-marketplace/issues/169)) ([e556ab4](https://github.com/lewk2/ps-legion-marketplace/commit/e556ab4be6e7ce4287106db4ed53fe2a25279c64))
* **overseer:** name Claude sessions after the Guardian and repository ([#321](https://github.com/lewk2/ps-legion-marketplace/issues/321)) ([edb519d](https://github.com/lewk2/ps-legion-marketplace/commit/edb519d751bb603ecf92e2e8a9aa6b40c92f8e8a))
* **overseer:** no run is left without a wait ([#195](https://github.com/lewk2/ps-legion-marketplace/issues/195)) ([51728a2](https://github.com/lewk2/ps-legion-marketplace/commit/51728a29f8dcfddb393ddecea71320f4a4b94233))
* **overseer:** one takeover brief and fewer limits checks ([#185](https://github.com/lewk2/ps-legion-marketplace/issues/185)) ([0de3dcd](https://github.com/lewk2/ps-legion-marketplace/commit/0de3dcde2e0642583c5363516922f7d2444b9067))
* **overseer:** re-plan when work drifts past its expected time ([#189](https://github.com/lewk2/ps-legion-marketplace/issues/189)) ([b4403ce](https://github.com/lewk2/ps-legion-marketplace/commit/b4403ce3161a775b7745ede4cc1325fb11ac636b))
* **overseer:** read owner files from the context pack ([#291](https://github.com/lewk2/ps-legion-marketplace/issues/291)) ([7a607a4](https://github.com/lewk2/ps-legion-marketplace/commit/7a607a4a32b9a0dec57066cb559a6a6fe11bf426))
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
* **remember:** personal repository notes, overrides and audiences ([#270](https://github.com/lewk2/ps-legion-marketplace/issues/270)) ([c910bb8](https://github.com/lewk2/ps-legion-marketplace/commit/c910bb82c6814e4ec3456c681f06a1e0be7bef68))
* **remote:** Copilot sign-in, login check and reopen on SSH, refused until proven ([#330](https://github.com/lewk2/ps-legion-marketplace/issues/330)) ([536c4e0](https://github.com/lewk2/ps-legion-marketplace/commit/536c4e045a476800722a7c4fe55653add8d535a0))
* **remote:** deploy Copilot with --tool copilot ([#326](https://github.com/lewk2/ps-legion-marketplace/issues/326)) ([7100fd5](https://github.com/lewk2/ps-legion-marketplace/commit/7100fd5abceed6761f164239b2544ab62e790ef3))
* **remote:** exchange protocol 5 with Copilot inventory ([#324](https://github.com/lewk2/ps-legion-marketplace/issues/324)) ([9398083](https://github.com/lewk2/ps-legion-marketplace/commit/93980830ff132dc3c08804834574f0170eeea053))
* **remote:** scripts and guides to prepare Windows and Linux workers ([#239](https://github.com/lewk2/ps-legion-marketplace/issues/239)) ([9f63db6](https://github.com/lewk2/ps-legion-marketplace/commit/9f63db69769d9c227c49ef700c88a0917df80a9b))
* **remote:** set up and update a remote worker with one command ([#225](https://github.com/lewk2/ps-legion-marketplace/issues/225)) ([e3c112e](https://github.com/lewk2/ps-legion-marketplace/commit/e3c112e15d7921124110a51a6b2a83da25450894))
* rename ps-ai to legion ([#28](https://github.com/lewk2/ps-legion-marketplace/issues/28)) ([92aedc5](https://github.com/lewk2/ps-legion-marketplace/commit/92aedc50a9553ebc67e834e27ece664aadd87b54))
* run the legion command from the Python app in the legion folder ([#47](https://github.com/lewk2/ps-legion-marketplace/issues/47)) ([ad39f52](https://github.com/lewk2/ps-legion-marketplace/commit/ad39f520b5978bbd37789ca03481c30c0ed7a219))
* **setup:** add legion to the shell profile PATH on macOS and Linux ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **setup:** allow the overseer to start legion members in Claude ([#31](https://github.com/lewk2/ps-legion-marketplace/issues/31)) ([f323f76](https://github.com/lewk2/ps-legion-marketplace/commit/f323f766b88a71774df100cd6a937fbb4bfeab1e))
* **setup:** install the llm-wiki knowledge base in every account ([#127](https://github.com/lewk2/ps-legion-marketplace/issues/127)) ([0e8cf25](https://github.com/lewk2/ps-legion-marketplace/commit/0e8cf25e0d4b73a150232e72a8f66619a2035996))
* **setup:** prove the knowledge wiki on three systems; turning it off removes it ([#129](https://github.com/lewk2/ps-legion-marketplace/issues/129)) ([0bd29af](https://github.com/lewk2/ps-legion-marketplace/commit/0bd29af68e22250e56c3fd22dec718e5e0fcf368))
* **setup:** put the knowledge hub under git ([#134](https://github.com/lewk2/ps-legion-marketplace/issues/134)) ([4257878](https://github.com/lewk2/ps-legion-marketplace/commit/4257878a456765a42c7474729458213f9faceff2))
* **skills:** confirm channel requests with a reaction ([#16](https://github.com/lewk2/ps-legion-marketplace/issues/16)) ([b5ef24b](https://github.com/lewk2/ps-legion-marketplace/commit/b5ef24b40c37a33ed6d82d11bdb2cf9bfccb985a))
* **skills:** plan and build from the repository's design ([#312](https://github.com/lewk2/ps-legion-marketplace/issues/312)) ([9af9aa4](https://github.com/lewk2/ps-legion-marketplace/commit/9af9aa4dde0bcd8576d3b8074af35340ddc546fb))
* **status:** list recently closed dispatches ([#232](https://github.com/lewk2/ps-legion-marketplace/issues/232)) ([191174e](https://github.com/lewk2/ps-legion-marketplace/commit/191174e7752d4efd1fe7b0e73fe858490041880f))
* **strategy:** activity log, head and legion repair ([#390](https://github.com/lewk2/ps-legion-marketplace/issues/390)) ([ed4d382](https://github.com/lewk2/ps-legion-marketplace/commit/ed4d382ead2688af1b739af586ac755879d7198a))
* **strategy:** goals, milestones and backlog as work items ([#154](https://github.com/lewk2/ps-legion-marketplace/issues/154)) ([a12814b](https://github.com/lewk2/ps-legion-marketplace/commit/a12814b24f16f03a8c8b0f257b3e4d234cfbdfb0))
* **strategy:** harden methods and track small requests as tasks ([#155](https://github.com/lewk2/ps-legion-marketplace/issues/155)) ([be211ee](https://github.com/lewk2/ps-legion-marketplace/commit/be211eeb4ae1dfb0d13ffe1d872af7172d72f4b4))
* **strategy:** one guard and safe removals for roadmap writes ([#387](https://github.com/lewk2/ps-legion-marketplace/issues/387)) ([7e70671](https://github.com/lewk2/ps-legion-marketplace/commit/7e7067170dad32936ca894e726d45918430ab572))
* **strategy:** per-file tags in reads and the activity read ([#391](https://github.com/lewk2/ps-legion-marketplace/issues/391)) ([e132ed1](https://github.com/lewk2/ps-legion-marketplace/commit/e132ed1ced4d2a863d3ab0f5a7817b9d504156ea))
* **strategy:** record the milestone stage on the milestone ([#233](https://github.com/lewk2/ps-legion-marketplace/issues/233)) ([218bb6f](https://github.com/lewk2/ps-legion-marketplace/commit/218bb6f7a2c52e75e12d343d50dd6424b0480c3b))
* **strategy:** refuse roadmap writes whose tags are stale ([#392](https://github.com/lewk2/ps-legion-marketplace/issues/392)) ([9a4ed8c](https://github.com/lewk2/ps-legion-marketplace/commit/9a4ed8cb0e53a7edf81f016ab781fc9a2f22dbf0))
* **strategy:** render the roadmap and closing progress in goals list ([#382](https://github.com/lewk2/ps-legion-marketplace/issues/382)) ([b2f9c1d](https://github.com/lewk2/ps-legion-marketplace/commit/b2f9c1d12bd24b954e7c336a1a32d5425d36c8c0))
* **strategy:** require a Guardian receipt for repository writes ([#404](https://github.com/lewk2/ps-legion-marketplace/issues/404)) ([3986d83](https://github.com/lewk2/ps-legion-marketplace/commit/3986d833cbda41c957cbb1641ebc744a0bb750bf))
* **strategy:** require tags on every roadmap write ([#395](https://github.com/lewk2/ps-legion-marketplace/issues/395)) ([919a552](https://github.com/lewk2/ps-legion-marketplace/commit/919a552dd89537cbb6db1814eb762d3e133cb62a))
* **telegram:** give each overseer its own bot ([#38](https://github.com/lewk2/ps-legion-marketplace/issues/38)) ([3b52015](https://github.com/lewk2/ps-legion-marketplace/commit/3b5201524e1a52bd624fedb423917719925471a2))
* **telegram:** run Telegram on Codex through a bridge and send script ([#41](https://github.com/lewk2/ps-legion-marketplace/issues/41)) ([cf439d2](https://github.com/lewk2/ps-legion-marketplace/commit/cf439d24fda9e2be69ad75276fb27a854282c506))
* **telegram:** set the bot command menu ([#157](https://github.com/lewk2/ps-legion-marketplace/issues/157)) ([50dd3ce](https://github.com/lewk2/ps-legion-marketplace/commit/50dd3cef770460eb9f411075cd25154d503c3721))
* **tools:** declare and validate tool roles ([#383](https://github.com/lewk2/ps-legion-marketplace/issues/383)) ([9c29ce4](https://github.com/lewk2/ps-legion-marketplace/commit/9c29ce4c014c5f4736130ddda52084d5c6d2d835))
* **tools:** recognize packaged CLIs in both packs and status ([#338](https://github.com/lewk2/ps-legion-marketplace/issues/338)) ([10cd63f](https://github.com/lewk2/ps-legion-marketplace/commit/10cd63f86316670a8a6e7478500677326e9f3e7e))
* transfer Guardians between repositories and give channels ([#181](https://github.com/lewk2/ps-legion-marketplace/issues/181)) ([97b7499](https://github.com/lewk2/ps-legion-marketplace/commit/97b7499cc3582b84e5563ec17cdc74dfac645838))
* **voice:** offline voice skill; Telegram audio in and out ([#146](https://github.com/lewk2/ps-legion-marketplace/issues/146)) ([d16e48c](https://github.com/lewk2/ps-legion-marketplace/commit/d16e48c14814306366be10e52eb25bba06c3c323))
* **workers:** check placement and version before launch ([#339](https://github.com/lewk2/ps-legion-marketplace/issues/339)) ([8f072a2](https://github.com/lewk2/ps-legion-marketplace/commit/8f072a24c953872de22d066a4a72e2fcd58f7877))


### Fixes

* **accounts:** add a container account from the home folder ([#317](https://github.com/lewk2/ps-legion-marketplace/issues/317)) ([79c4f9e](https://github.com/lewk2/ps-legion-marketplace/commit/79c4f9ea286d45f7a8c161989fa092a752f83618))
* **accounts:** isolate launch and probe environments ([#340](https://github.com/lewk2/ps-legion-marketplace/issues/340)) ([b6f556d](https://github.com/lewk2/ps-legion-marketplace/commit/b6f556de217387b11cb6d17ca48ec6170e44e013))
* **accounts:** verify sign-in before quota and clear pins on removal ([#342](https://github.com/lewk2/ps-legion-marketplace/issues/342)) ([3f0f202](https://github.com/lewk2/ps-legion-marketplace/commit/3f0f2021ae1b79340245df3fc1584c482e1713c8))
* align the repository with the legion methods ([#158](https://github.com/lewk2/ps-legion-marketplace/issues/158)) ([febad83](https://github.com/lewk2/ps-legion-marketplace/commit/febad83c9f351704564351358434bdac8eac9b8a))
* **channels:** connect current channels on a bare launch and warn the owner on the channel ([#179](https://github.com/lewk2/ps-legion-marketplace/issues/179)) ([bb97d28](https://github.com/lewk2/ps-legion-marketplace/commit/bb97d284684ec6bba0042dd74058dbc0226de273))
* **channels:** use one repository key for Guardian registrations ([#400](https://github.com/lewk2/ps-legion-marketplace/issues/400)) ([8505d82](https://github.com/lewk2/ps-legion-marketplace/commit/8505d827b89fa5e49c0e838d293de5d7808d34e0))
* **ci:** pass the source fallback only on a direct main push ([#34](https://github.com/lewk2/ps-legion-marketplace/issues/34)) ([b81f52c](https://github.com/lewk2/ps-legion-marketplace/commit/b81f52c867e2ea861c425f8ecded83cba0e3598c))
* **ci:** pass the token to the report timing step ([#42](https://github.com/lewk2/ps-legion-marketplace/issues/42)) ([664ffbf](https://github.com/lewk2/ps-legion-marketplace/commit/664ffbf89ec5cad67d74b14d42d4d35f210708e3))
* clarify SSH worker onboarding ([#242](https://github.com/lewk2/ps-legion-marketplace/issues/242)) ([8dc4ec3](https://github.com/lewk2/ps-legion-marketplace/commit/8dc4ec36b9b3703bf676a80455ffe1a5fddbb47e))
* **claude:** legion runs never start channel plugins ([#18](https://github.com/lewk2/ps-legion-marketplace/issues/18)) ([dbbd838](https://github.com/lewk2/ps-legion-marketplace/commit/dbbd838093edde9ff72af2fc1c98aef44fc31870))
* **cli:** list every account for a bare legion limits ([#106](https://github.com/lewk2/ps-legion-marketplace/issues/106)) ([3e80cbb](https://github.com/lewk2/ps-legion-marketplace/commit/3e80cbb66e26b637301a5cf7c2199823c3c84912))
* **cli:** refuse every legion command for members ([#436](https://github.com/lewk2/ps-legion-marketplace/issues/436)) ([75b96f1](https://github.com/lewk2/ps-legion-marketplace/commit/75b96f1092fa267d45ee6972b4e8cc9d41509059))
* close milestone 2 review findings on test fences and wording ([#57](https://github.com/lewk2/ps-legion-marketplace/issues/57)) ([8858f83](https://github.com/lewk2/ps-legion-marketplace/commit/8858f83a25329686cd02c059c3fbc6ed9cdc4fbd))
* close milestone 2 third review findings ([#62](https://github.com/lewk2/ps-legion-marketplace/issues/62)) ([e5e68dd](https://github.com/lewk2/ps-legion-marketplace/commit/e5e68ddf5a84a8170bfe56a944c589fcce1bed3e))
* **copilot:** grant the run folder with --add-dir ([#318](https://github.com/lewk2/ps-legion-marketplace/issues/318)) ([afcc1cc](https://github.com/lewk2/ps-legion-marketplace/commit/afcc1cc46a314dcaee8821e9cdf318698af5b413))
* **dispatch:** collect a run that left read-only folders ([#258](https://github.com/lewk2/ps-legion-marketplace/issues/258)) ([1f70483](https://github.com/lewk2/ps-legion-marketplace/commit/1f7048343dea732c3ed8f0fcafce3374f1013dd7))
* **dispatch:** collect Windows runs with read-only hardlinks ([#336](https://github.com/lewk2/ps-legion-marketplace/issues/336)) ([919632e](https://github.com/lewk2/ps-legion-marketplace/commit/919632e065312d426f6bb062a2a25d3f3a33847e))
* **dispatch:** keep member commits made on another branch ([#306](https://github.com/lewk2/ps-legion-marketplace/issues/306)) ([15780fa](https://github.com/lewk2/ps-legion-marketplace/commit/15780fae2d8596659ad24c1fd2a05dfb237fadc0))
* **dispatch:** keep the commits of a failed or stopped build ([#220](https://github.com/lewk2/ps-legion-marketplace/issues/220)) ([685a45d](https://github.com/lewk2/ps-legion-marketplace/commit/685a45d29eb3bd2f7f745251b2f4e24fd5bb1aa4))
* **dispatch:** omit the Legion server from member launches ([#431](https://github.com/lewk2/ps-legion-marketplace/issues/431)) ([cd1d8ee](https://github.com/lewk2/ps-legion-marketplace/commit/cd1d8ee364100925750077b3cd771f6a327660a5))
* **dispatch:** refuse brief paths the member cannot see ([#298](https://github.com/lewk2/ps-legion-marketplace/issues/298)) ([197c3b7](https://github.com/lewk2/ps-legion-marketplace/commit/197c3b771f461aaa083154c1207ff46dbf10bd5a))
* **dispatch:** say when a model is not available ([#319](https://github.com/lewk2/ps-legion-marketplace/issues/319)) ([cb91cb6](https://github.com/lewk2/ps-legion-marketplace/commit/cb91cb62f4d8d01b60b4cdc93d8c3d4b1d753ae2))
* **dispatch:** tell members where to write the collected report ([#219](https://github.com/lewk2/ps-legion-marketplace/issues/219)) ([51d5898](https://github.com/lewk2/ps-legion-marketplace/commit/51d589854743254a9d6e876b1c6a1b6e8f12ec82))
* **dispatch:** wait briefly for the repository guard ([#401](https://github.com/lewk2/ps-legion-marketplace/issues/401)) ([c3e94f1](https://github.com/lewk2/ps-legion-marketplace/commit/c3e94f1136cca1b7d1a4c1a6ec65c5d5f2d7c6f7))
* **distribution:** allow packaged channel tool references ([#364](https://github.com/lewk2/ps-legion-marketplace/issues/364)) ([06586db](https://github.com/lewk2/ps-legion-marketplace/commit/06586db88c562a3cf721694183a8932727015dbe))
* drop an unreachable raise and two stale doc lines ([#124](https://github.com/lewk2/ps-legion-marketplace/issues/124)) ([fbc5e14](https://github.com/lewk2/ps-legion-marketplace/commit/fbc5e1453bb5f169aa6a3ede4e02e76db693bdfc))
* **goals:** refuse an unreadable task folder before finishing ([#315](https://github.com/lewk2/ps-legion-marketplace/issues/315)) ([c90bf49](https://github.com/lewk2/ps-legion-marketplace/commit/c90bf49b31f802834ca6bc18ffb27e1248da0583))
* **inbox:** read only the leased repository's inbox ([#302](https://github.com/lewk2/ps-legion-marketplace/issues/302)) ([a09ae6c](https://github.com/lewk2/ps-legion-marketplace/commit/a09ae6cbf092fff5510963e1940f2c2f809f79ea))
* **install:** allow a slow first start in the CLI version check ([#428](https://github.com/lewk2/ps-legion-marketplace/issues/428)) ([5b097b5](https://github.com/lewk2/ps-legion-marketplace/commit/5b097b5d241f38e027fd420a61475530757ec046))
* **install:** check the original shell PATH during Unix bootstrap ([#412](https://github.com/lewk2/ps-legion-marketplace/issues/412)) ([c0dd49a](https://github.com/lewk2/ps-legion-marketplace/commit/c0dd49aeb41f8365d06496a22e5e5261f4aad157))
* **install:** keep a repeat install quiet ([#421](https://github.com/lewk2/ps-legion-marketplace/issues/421)) ([559d15e](https://github.com/lewk2/ps-legion-marketplace/commit/559d15ed93f528598459b4166f891fc482ea052e))
* **install:** keep account launchers across reinstall ([#25](https://github.com/lewk2/ps-legion-marketplace/issues/25)) ([dd1f1e2](https://github.com/lewk2/ps-legion-marketplace/commit/dd1f1e24ff3b8bec7902c00fb609f3ddbf22a5e6))
* **install:** lock cryptography with a Windows ARM64 wheel ([#388](https://github.com/lewk2/ps-legion-marketplace/issues/388)) ([11acfdf](https://github.com/lewk2/ps-legion-marketplace/commit/11acfdf9e5249d46eb208942e87631b4223ff019))
* **install:** PowerShell 7.4 is the minimum ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** record only what legion adds and ask before recording it ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** refuse a linked ~/.legion/bin and stop purge when records changed after its preview ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** remove the owner command when its last target is uninstalled ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **install:** resolve milestone four release findings ([#85](https://github.com/lewk2/ps-legion-marketplace/issues/85)) ([55704fd](https://github.com/lewk2/ps-legion-marketplace/commit/55704fdbc2d0fda5e0d3f4ddc42edfa66ca09c1f))
* **install:** scope the Unix PATH snapshot to install and update ([#416](https://github.com/lewk2/ps-legion-marketplace/issues/416)) ([0cd2546](https://github.com/lewk2/ps-legion-marketplace/commit/0cd25467333309baae8fff108af87b95460e8733))
* **install:** show bootstrap prompts, progress and result ([#139](https://github.com/lewk2/ps-legion-marketplace/issues/139)) ([bb815b9](https://github.com/lewk2/ps-legion-marketplace/commit/bb815b9097df1508104ea94ab73f9b29a772109a))
* **install:** verify stock CLI versions before planning plugin work ([#411](https://github.com/lewk2/ps-legion-marketplace/issues/411)) ([593c1b2](https://github.com/lewk2/ps-legion-marketplace/commit/593c1b2e934087c521efb75d1adcab6d94d6f2ad))
* **launcher:** Guardian onboarding asks the name and lists channels ([#267](https://github.com/lewk2/ps-legion-marketplace/issues/267)) ([5503299](https://github.com/lewk2/ps-legion-marketplace/commit/55032996238e2e002be3ca1298c44087c9eb274e))
* **launch:** resume only the recorded session ([#349](https://github.com/lewk2/ps-legion-marketplace/issues/349)) ([f6fe699](https://github.com/lewk2/ps-legion-marketplace/commit/f6fe69972c9b78bc772205a5b1487cd5a388b23f))
* **lease:** find the agent session from Git Bash on Windows ([#107](https://github.com/lewk2/ps-legion-marketplace/issues/107)) ([3cd257e](https://github.com/lewk2/ps-legion-marketplace/commit/3cd257ec963841a73dcfc9ca8cae93cfb229ecae))
* **lease:** keep a same-tick parent in the process chain ([#81](https://github.com/lewk2/ps-legion-marketplace/issues/81)) ([30e9a0a](https://github.com/lewk2/ps-legion-marketplace/commit/30e9a0a05e6265a6e16ca2e172c9d0f8f672b52e))
* **lease:** Legion refuses writes from a session without the lease ([#165](https://github.com/lewk2/ps-legion-marketplace/issues/165)) ([937327d](https://github.com/lewk2/ps-legion-marketplace/commit/937327dc21d011360025074728e57a033210305b))
* **lease:** never record the Codex app-server as the owner ([#97](https://github.com/lewk2/ps-legion-marketplace/issues/97)) ([476f10a](https://github.com/lewk2/ps-legion-marketplace/commit/476f10a9bc0059dbe3a9b04965e4c3190c8bac32))
* **lease:** resolve conversation identity consistently ([#348](https://github.com/lewk2/ps-legion-marketplace/issues/348)) ([3281a24](https://github.com/lewk2/ps-legion-marketplace/commit/3281a24b50ada1e8cc49dfb505d9ac6c582eaa44))
* **lease:** skip the legion launcher when finding the session ([#75](https://github.com/lewk2/ps-legion-marketplace/issues/75)) ([cd8585c](https://github.com/lewk2/ps-legion-marketplace/commit/cd8585cf1cf28cd651637f997f18345ea4fc3381))
* **lease:** the launched session proves it owns the lease ([#161](https://github.com/lewk2/ps-legion-marketplace/issues/161)) ([e41ca43](https://github.com/lewk2/ps-legion-marketplace/commit/e41ca43134c493a6d312e916a011359693ba779b))
* **legion:** own pending results through resolution ([#91](https://github.com/lewk2/ps-legion-marketplace/issues/91)) ([cd2cb9d](https://github.com/lewk2/ps-legion-marketplace/commit/cd2cb9dcf501434e61f520cc1025bb27a96b351a))
* **limits:** keep the quota result when temporary cleanup fails ([#352](https://github.com/lewk2/ps-legion-marketplace/issues/352)) ([17fa893](https://github.com/lewk2/ps-legion-marketplace/commit/17fa8933a9b583e472f3bf0593aeda9bc25dab8d))
* **limits:** limit checks no longer load the current repository's settings and hooks ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* **limits:** renew an expired Claude access token and allow a cold client start ([#222](https://github.com/lewk2/ps-legion-marketplace/issues/222)) ([8a7447d](https://github.com/lewk2/ps-legion-marketplace/commit/8a7447d4a354e402a12f1600e736b552f0daa55f))
* **limits:** show self-hosted Codex providers as no limit ([#254](https://github.com/lewk2/ps-legion-marketplace/issues/254)) ([0b0a9f1](https://github.com/lewk2/ps-legion-marketplace/commit/0b0a9f1b70b50f3a233f4fa8ffe9e7c9a244b0ac))
* **limits:** show which accounts share one subscription ([#246](https://github.com/lewk2/ps-legion-marketplace/issues/246)) ([9af814e](https://github.com/lewk2/ps-legion-marketplace/commit/9af814eb10a7368cdabb5550c7554e4138bf8809))
* **limits:** warn before the overseer's own limits run out ([#162](https://github.com/lewk2/ps-legion-marketplace/issues/162)) ([75a1b90](https://github.com/lewk2/ps-legion-marketplace/commit/75a1b90e8c7c737619d58af0d02791d958d674c8))
* **mcp:** cancel tool calls at the boundary with psutil ([#98](https://github.com/lewk2/ps-legion-marketplace/issues/98)) ([0f195ce](https://github.com/lewk2/ps-legion-marketplace/commit/0f195ce2ae21419020ef613b10d56a30718be7e8))
* **mcp:** refuse Legion access for member sessions ([#425](https://github.com/lewk2/ps-legion-marketplace/issues/425)) ([bb1e718](https://github.com/lewk2/ps-legion-marketplace/commit/bb1e71835c013b990c62c5137fef1a1db901b5aa))
* **mcp:** register the MCP server where Codex reads it ([#102](https://github.com/lewk2/ps-legion-marketplace/issues/102)) ([2459764](https://github.com/lewk2/ps-legion-marketplace/commit/24597645768c3fd34323a1128ceca787c3e3cba4))
* milestone 3 end-review fixes ([#74](https://github.com/lewk2/ps-legion-marketplace/issues/74)) ([9fc61dc](https://github.com/lewk2/ps-legion-marketplace/commit/9fc61dc9fa61eaa73de2f82ad6227a783df32a19))
* **overseer:** keep a Codex overseer on Telegram reachable ([#43](https://github.com/lewk2/ps-legion-marketplace/issues/43)) ([bff29a4](https://github.com/lewk2/ps-legion-marketplace/commit/bff29a44b9f9f7f56b677c1f0517187646a8e40d))
* **overseer:** keep watch on pending results per tool ([#96](https://github.com/lewk2/ps-legion-marketplace/issues/96)) ([2070ab8](https://github.com/lewk2/ps-legion-marketplace/commit/2070ab8294ea526cd5a75f558c2d077e7db46d50))
* **overseer:** route work by placement rules and machine capabilities ([#248](https://github.com/lewk2/ps-legion-marketplace/issues/248)) ([67af0be](https://github.com/lewk2/ps-legion-marketplace/commit/67af0be31eb95ad3898faed4f8c1f8c782db714d))
* **overseer:** say when a channel's bot folder or token is missing ([#54](https://github.com/lewk2/ps-legion-marketplace/issues/54)) ([9505b2a](https://github.com/lewk2/ps-legion-marketplace/commit/9505b2a9a48f3c3fa17510847f1fbb96bc0b4dbc))
* **overseer:** select independent agents by task ([#92](https://github.com/lewk2/ps-legion-marketplace/issues/92)) ([c4e2a2a](https://github.com/lewk2/ps-legion-marketplace/commit/c4e2a2a9e6cf44f4a8bebbeb001868b5af68f14b))
* **overseer:** trim routing and Telegram voice rules ([#100](https://github.com/lewk2/ps-legion-marketplace/issues/100)) ([d377896](https://github.com/lewk2/ps-legion-marketplace/commit/d37789641db31d756c5dd09eb4bd86da5e5b7406))
* point links and defaults to ps-legion-marketplace ([#30](https://github.com/lewk2/ps-legion-marketplace/issues/30)) ([258fb6f](https://github.com/lewk2/ps-legion-marketplace/commit/258fb6fe23c5373a1a222df99044d4cee57f3600))
* **python:** close milestone 2 review findings on process, lease and cache robustness ([#58](https://github.com/lewk2/ps-legion-marketplace/issues/58)) ([2945179](https://github.com/lewk2/ps-legion-marketplace/commit/2945179cef347ed7f6026816f7edd5fb6565875b))
* **python:** close milestone 2 second review findings on lease, nudge and update ([#60](https://github.com/lewk2/ps-legion-marketplace/issues/60)) ([bdf312c](https://github.com/lewk2/ps-legion-marketplace/commit/bdf312c5969c900a3c871da4a850a17d6067f52b))
* **remote:** closing fixes for the remote worker milestone ([#265](https://github.com/lewk2/ps-legion-marketplace/issues/265)) ([a3928be](https://github.com/lewk2/ps-legion-marketplace/commit/a3928be280c578701beff0fb86ddfec403a398e3))
* **remote:** prepare Python on a fresh Windows worker ([#243](https://github.com/lewk2/ps-legion-marketplace/issues/243)) ([5898d99](https://github.com/lewk2/ps-legion-marketplace/commit/5898d994cff80c69cc6376ec50d0a907ba673dd0))
* **remote:** reach Windows, Linux and macOS workers from any host ([#238](https://github.com/lewk2/ps-legion-marketplace/issues/238)) ([4b45228](https://github.com/lewk2/ps-legion-marketplace/commit/4b45228fb640b92b70f7cf53ff883083c0377ee8))
* **remote:** report an expired SSH deadline reliably ([#227](https://github.com/lewk2/ps-legion-marketplace/issues/227)) ([aa90da8](https://github.com/lewk2/ps-legion-marketplace/commit/aa90da899b23aed4b52276f7263d032f476770bc))
* **remote:** restore the process tests after the Copilot login check ([#332](https://github.com/lewk2/ps-legion-marketplace/issues/332)) ([95ea525](https://github.com/lewk2/ps-legion-marketplace/commit/95ea52579f7c8b5e593f685ff59e1a18a1441dcc))
* repair process tests broken by the one-way refactors ([17fa893](https://github.com/lewk2/ps-legion-marketplace/commit/17fa8933a9b583e472f3bf0593aeda9bc25dab8d))
* **repository:** refuse dismissal while another Guardian is awake ([#407](https://github.com/lewk2/ps-legion-marketplace/issues/407)) ([c47bf08](https://github.com/lewk2/ps-legion-marketplace/commit/c47bf08a79ed2f8cb9dc7cb26b07ddba35a8d265))
* **runs:** stop the macOS run supervisor from spinning the CPU ([#216](https://github.com/lewk2/ps-legion-marketplace/issues/216)) ([d7a4304](https://github.com/lewk2/ps-legion-marketplace/commit/d7a43048a99952cea8caa6567ffd864e42bce0b7))
* **run:** treat EPERM from an exiting process group as gone ([#280](https://github.com/lewk2/ps-legion-marketplace/issues/280)) ([b13bb69](https://github.com/lewk2/ps-legion-marketplace/commit/b13bb6909b681c2b886032d1c2493278e263e404))
* **self-update:** open the relaunch console minimized and unfocused ([#147](https://github.com/lewk2/ps-legion-marketplace/issues/147)) ([4464da4](https://github.com/lewk2/ps-legion-marketplace/commit/4464da42da39eec62cdb09cf5f8f41d9bb179808))
* session issues found on 0.37.0 ([#209](https://github.com/lewk2/ps-legion-marketplace/issues/209)) ([a7259e4](https://github.com/lewk2/ps-legion-marketplace/commit/a7259e4bf2ec625e45147ea91fcbbe1f46676831))
* **skills:** never block the session with a question dialog ([#277](https://github.com/lewk2/ps-legion-marketplace/issues/277)) ([94b34bc](https://github.com/lewk2/ps-legion-marketplace/commit/94b34bc01b05388fe0cb202dc335b54264a26354))
* **skills:** respect member strategy access by capability ([#373](https://github.com/lewk2/ps-legion-marketplace/issues/373)) ([e02c83c](https://github.com/lewk2/ps-legion-marketplace/commit/e02c83c4f1571cd885062bf322d4f4f3d8e369b8))
* **skills:** respect placement rules and verified capabilities ([#370](https://github.com/lewk2/ps-legion-marketplace/issues/370)) ([cc74e77](https://github.com/lewk2/ps-legion-marketplace/commit/cc74e779883f4fd91423b06a3bb868fefcbf25f1))
* **telegram:** honor owner voice and format ([#93](https://github.com/lewk2/ps-legion-marketplace/issues/93)) ([0e08c19](https://github.com/lewk2/ps-legion-marketplace/commit/0e08c197ce237efa606cda27cf5be74ef3867d5c))
* **telegram:** Legion finishes pairing itself ([#279](https://github.com/lewk2/ps-legion-marketplace/issues/279)) ([d909235](https://github.com/lewk2/ps-legion-marketplace/commit/d9092354eecff69d0210ccad621b490bf4ebc843))
* **tests:** build test repositories with the per-Guardian layout ([#402](https://github.com/lewk2/ps-legion-marketplace/issues/402)) ([d94b47c](https://github.com/lewk2/ps-legion-marketplace/commit/d94b47cb7e33bc0b9e9aa570d5279cd5bc35f28c))
* **tests:** keep tests out of the real user PATH ([#49](https://github.com/lewk2/ps-legion-marketplace/issues/49)) ([ba7af00](https://github.com/lewk2/ps-legion-marketplace/commit/ba7af007ca8cd66c41f69b4d705a8abad2571be3))
* **tests:** resolve leftover merge markers in the account tests ([#328](https://github.com/lewk2/ps-legion-marketplace/issues/328)) ([b9e4479](https://github.com/lewk2/ps-legion-marketplace/commit/b9e4479feb0e065a772b5dfacfee01855bc472f7))
* **tests:** restore the process tests on Linux and macOS ([#410](https://github.com/lewk2/ps-legion-marketplace/issues/410)) ([48c6879](https://github.com/lewk2/ps-legion-marketplace/commit/48c6879dcd7f62860aa3ebbeee34017abbcfa903))
* **turn-end:** recognise Copilot's real agentStop payload ([#292](https://github.com/lewk2/ps-legion-marketplace/issues/292)) ([5fe710e](https://github.com/lewk2/ps-legion-marketplace/commit/5fe710e21ae63dbf181944c6e0e7f8f57094b0ad))
* **update:** relaunch with the updated Legion ([#163](https://github.com/lewk2/ps-legion-marketplace/issues/163)) ([528c21e](https://github.com/lewk2/ps-legion-marketplace/commit/528c21e13405b08bd3693c0c9d4301dab19026aa))
* **update:** remind to relaunch open sessions ([#304](https://github.com/lewk2/ps-legion-marketplace/issues/304)) ([f16ce35](https://github.com/lewk2/ps-legion-marketplace/commit/f16ce35e2fd1ff5e09b2b13c2f2f5e3cdf2ca785))
* **update:** show progress and bound each tool command ([#199](https://github.com/lewk2/ps-legion-marketplace/issues/199)) ([a32fef2](https://github.com/lewk2/ps-legion-marketplace/commit/a32fef2b987abd27e13ab8887fecbd018d751be6))
* **update:** show progress and stop a slow self-update check early ([#174](https://github.com/lewk2/ps-legion-marketplace/issues/174)) ([9fede0e](https://github.com/lewk2/ps-legion-marketplace/commit/9fede0e21e5959ef2250abccd2c01cb1f008eaf1))
* **update:** warn when members are still running ([#301](https://github.com/lewk2/ps-legion-marketplace/issues/301)) ([b0b31cb](https://github.com/lewk2/ps-legion-marketplace/commit/b0b31cbf6879ac459fbd0629dbaf1a06f8e3bf0e))
* **update:** write generated files with the new version ([#108](https://github.com/lewk2/ps-legion-marketplace/issues/108)) ([a3660da](https://github.com/lewk2/ps-legion-marketplace/commit/a3660da063effdbc2ed0ccb07cb846364f3f8356))
* **windows:** Guardian menu hint, Terminal relaunch and hidden helper windows ([#171](https://github.com/lewk2/ps-legion-marketplace/issues/171)) ([daafcc0](https://github.com/lewk2/ps-legion-marketplace/commit/daafcc0fbda2a7951234f3e53f131be6ac1fde7b))
* **windows:** start the remote worker supervisor with a hidden console ([#207](https://github.com/lewk2/ps-legion-marketplace/issues/207)) ([93fe42c](https://github.com/lewk2/ps-legion-marketplace/commit/93fe42c9ef51496e47bd53575892c5dfcbb6cc6e))
* **windows:** start the remote worker supervisor with a hidden console, not detached ([93fe42c](https://github.com/lewk2/ps-legion-marketplace/commit/93fe42c9ef51496e47bd53575892c5dfcbb6cc6e))


### Speed

* **update:** list only Legion's marketplace for Codex ([#237](https://github.com/lewk2/ps-legion-marketplace/issues/237)) ([c65e38e](https://github.com/lewk2/ps-legion-marketplace/commit/c65e38e67ab039bd63b3cb33120a58fe213e629e))


### Documentation

* add a contribution policy with a sign-off check ([#230](https://github.com/lewk2/ps-legion-marketplace/issues/230)) ([e328afb](https://github.com/lewk2/ps-legion-marketplace/commit/e328afb3e40128429e8feb6cd3a4fe700d564681))
* add a MacBook and DGX Spark setup card ([#255](https://github.com/lewk2/ps-legion-marketplace/issues/255)) ([73f43b9](https://github.com/lewk2/ps-legion-marketplace/commit/73f43b9c8eb7beb06493fa4f1133c54dc742fc63))
* add release summary to the GitHub Release, not the release pull request ([#22](https://github.com/lewk2/ps-legion-marketplace/issues/22)) ([ede19d2](https://github.com/lewk2/ps-legion-marketplace/commit/ede19d2ab4640d26d27d9ca5c694003463986a92))
* **agents:** keep tracked GitHub issues in step with the roadmap ([#192](https://github.com/lewk2/ps-legion-marketplace/issues/192)) ([09ee662](https://github.com/lewk2/ps-legion-marketplace/commit/09ee6628494457736ea1de850d8508dbd559f48f))
* describe the bootstrap, update and catalog; drop duplicate account verbs ([#120](https://github.com/lewk2/ps-legion-marketplace/issues/120)) ([326e974](https://github.com/lewk2/ps-legion-marketplace/commit/326e9742137e7ca441f6877bba2e13dd13c5e90e))
* design MCP tools by noun ([#423](https://github.com/lewk2/ps-legion-marketplace/issues/423)) ([b2c2ea4](https://github.com/lewk2/ps-legion-marketplace/commit/b2c2ea486652cf78fd3823ae02be10b4bb389dae))
* design one channel path ([#437](https://github.com/lewk2/ps-legion-marketplace/issues/437)) ([c96aea8](https://github.com/lewk2/ps-legion-marketplace/commit/c96aea8948ef577ce33a2e3b11f261c2b5d366d7))
* **design:** Copilot in every placement ([#320](https://github.com/lewk2/ps-legion-marketplace/issues/320)) ([1d2b2d6](https://github.com/lewk2/ps-legion-marketplace/commit/1d2b2d6fb0528c72b1c12ed6b9981ffe69e3785b))
* document legion run for an account's tool ([#236](https://github.com/lewk2/ps-legion-marketplace/issues/236)) ([c3313b5](https://github.com/lewk2/ps-legion-marketplace/commit/c3313b5d0f71425093fa73069981191b2a7d8170))
* **knowledge:** add the System Coherence method ([#311](https://github.com/lewk2/ps-legion-marketplace/issues/311)) ([0d281a2](https://github.com/lewk2/ps-legion-marketplace/commit/0d281a2ac00c9813337d122591c6d2a04eb0363d))
* make the stress workflow an on-demand diagnostic ([#359](https://github.com/lewk2/ps-legion-marketplace/issues/359)) ([f1e034e](https://github.com/lewk2/ps-legion-marketplace/commit/f1e034e35b9f65a799987b38811dc0d4bbc345ea))
* match the author's setup card to their story ([#253](https://github.com/lewk2/ps-legion-marketplace/issues/253)) ([b4013a0](https://github.com/lewk2/ps-legion-marketplace/commit/b4013a0e5741c662d48ea1c84cfe94b55215d339))
* one home per rule in the skills; trim the reference to what is true now ([#122](https://github.com/lewk2/ps-legion-marketplace/issues/122)) ([3f7897d](https://github.com/lewk2/ps-legion-marketplace/commit/3f7897d87407791fc3def00aed96ddcf63b5cc2d))
* **overseer:** attach host records to the Judge's brief ([#413](https://github.com/lewk2/ps-legion-marketplace/issues/413)) ([81dc6d6](https://github.com/lewk2/ps-legion-marketplace/commit/81dc6d6d191e8e4b1b7251730bd1b35eec3a5de0))
* **overseer:** make simplicity and doc precision part of every task and review ([#221](https://github.com/lewk2/ps-legion-marketplace/issues/221)) ([ffc7c7f](https://github.com/lewk2/ps-legion-marketplace/commit/ffc7c7f0fab30c5cbaaf120800348bae40594e73))
* **overseer:** pace check covers the whole request ([#200](https://github.com/lewk2/ps-legion-marketplace/issues/200)) ([66e8651](https://github.com/lewk2/ps-legion-marketplace/commit/66e8651738ec439f07fe4560845d8455ec2900d8))
* **overseer:** read the owner notes again before each launch and review ([#111](https://github.com/lewk2/ps-legion-marketplace/issues/111)) ([75473de](https://github.com/lewk2/ps-legion-marketplace/commit/75473de8f90678d184ea261ee4e4a4712064c47e))
* **overseer:** relay the recorded roadmap unchanged for where requests ([#381](https://github.com/lewk2/ps-legion-marketplace/issues/381)) ([d5f6dbf](https://github.com/lewk2/ps-legion-marketplace/commit/d5f6dbf4e932eb1f1287bf8228958ada1a288971))
* **overseer:** three rules at the top of the checklist ([e054896](https://github.com/lewk2/ps-legion-marketplace/commit/e054896c7e11170a370add95122459a745df32d2))
* quick start hints for remote PC setup ([#245](https://github.com/lewk2/ps-legion-marketplace/issues/245)) ([206bc35](https://github.com/lewk2/ps-legion-marketplace/commit/206bc3555e55542a254f77d9340cacc8e5d4ab2b))
* **readme:** add hints from real use ([#293](https://github.com/lewk2/ps-legion-marketplace/issues/293)) ([1fa357b](https://github.com/lewk2/ps-legion-marketplace/commit/1fa357b8d1909a058785e63eb2d1fa841b6b7a08))
* **readme:** open with the problem Legion solves ([#166](https://github.com/lewk2/ps-legion-marketplace/issues/166)) ([ba56ddf](https://github.com/lewk2/ps-legion-marketplace/commit/ba56ddf0d69864e14290bfbea37855e49fe017e9))
* **readme:** tell why Legion exists and what it gives ([#186](https://github.com/lewk2/ps-legion-marketplace/issues/186)) ([356a06e](https://github.com/lewk2/ps-legion-marketplace/commit/356a06e0187c5d998b7b86b86b69eb61c84ef2e3))
* setups that work ([#252](https://github.com/lewk2/ps-legion-marketplace/issues/252)) ([a4d2390](https://github.com/lewk2/ps-legion-marketplace/commit/a4d239062de0b30f3bbdcca80fcf7c47c5772a60))
* **skills:** members run tracked checks ([#316](https://github.com/lewk2/ps-legion-marketplace/issues/316)) ([051e0fc](https://github.com/lewk2/ps-legion-marketplace/commit/051e0fca25056cf0b55ec122ab24425f69800de4))
* **skills:** named APIs, size check, check command, handoff appends ([#300](https://github.com/lewk2/ps-legion-marketplace/issues/300)) ([faee54c](https://github.com/lewk2/ps-legion-marketplace/commit/faee54c187bc29627ba475aa77a40dfa60b6e824))
* **skills:** one home for conflicting skill rules ([#259](https://github.com/lewk2/ps-legion-marketplace/issues/259)) ([bc80c6d](https://github.com/lewk2/ps-legion-marketplace/commit/bc80c6d0ae3a6c9a18177587fe1ecc2a71b4edb6))
* **skills:** read the lease from status ([#152](https://github.com/lewk2/ps-legion-marketplace/issues/152)) ([6ae58f9](https://github.com/lewk2/ps-legion-marketplace/commit/6ae58f9ab06ad9309ff5b7603177799311d14bdd))
* **skills:** reviewable pull requests, ruling scope and diagrams ([#295](https://github.com/lewk2/ps-legion-marketplace/issues/295)) ([2b556bf](https://github.com/lewk2/ps-legion-marketplace/commit/2b556bf1012df86c7efb52154bf271edc20ff66b))
* **tools:** add a spec for adding a new CLI ([#353](https://github.com/lewk2/ps-legion-marketplace/issues/353)) ([7541129](https://github.com/lewk2/ps-legion-marketplace/commit/7541129072bdaaf80a9a1ee16c7a4bc109a60b2c))


### Refactoring

* **accounts:** prepare profiles from skill formats ([#341](https://github.com/lewk2/ps-legion-marketplace/issues/341)) ([9a669f4](https://github.com/lewk2/ps-legion-marketplace/commit/9a669f4a8b718962906f8ef8b22a7a336227ceb7))
* **channels:** keep each CLI's channel integration in the channel skill ([#360](https://github.com/lewk2/ps-legion-marketplace/issues/360)) ([042f33e](https://github.com/lewk2/ps-legion-marketplace/commit/042f33ee189ed26f1b5d0f9f72df3e33121cccc6))
* **container:** read the account variable from configEnv; Copilot guest probe ([#327](https://github.com/lewk2/ps-legion-marketplace/issues/327)) ([0e76b62](https://github.com/lewk2/ps-legion-marketplace/commit/0e76b62a45f1c67c53726eaf7a48dc35dc4b1d92))
* **context:** say in one line that the context changed ([#438](https://github.com/lewk2/ps-legion-marketplace/issues/438)) ([50bfa50](https://github.com/lewk2/ps-legion-marketplace/commit/50bfa50de76b48be2c6a5e6e5a36c81255510238))
* **context:** simplify pack and takeover ([#296](https://github.com/lewk2/ps-legion-marketplace/issues/296)) ([27afd53](https://github.com/lewk2/ps-legion-marketplace/commit/27afd53acf101f7530429fa696299dd07527952c))
* **copilot:** keep Copilot rules in its skill ([#333](https://github.com/lewk2/ps-legion-marketplace/issues/333)) ([329817f](https://github.com/lewk2/ps-legion-marketplace/commit/329817facbfcc07e9d8e816b9bf736aafa23f016))
* **dispatch:** one worker entry for every placement ([#213](https://github.com/lewk2/ps-legion-marketplace/issues/213)) ([8319ee6](https://github.com/lewk2/ps-legion-marketplace/commit/8319ee6e102e6945ad2cc02658c9fa33cee75983))
* **foundry:** select provider recipes from packaged skills ([#345](https://github.com/lewk2/ps-legion-marketplace/issues/345)) ([95f5d43](https://github.com/lewk2/ps-legion-marketplace/commit/95f5d43dda008d8774b48f31258d4e2e88314a2a))
* **install:** discover plugin origin and installed copies through skills ([#350](https://github.com/lewk2/ps-legion-marketplace/issues/350)) ([bdddade](https://github.com/lewk2/ps-legion-marketplace/commit/bdddade5019d6645c71cfe90dc3257849f3ca35a))
* **installer:** typed tools catalog; honour registered account commands ([#114](https://github.com/lewk2/ps-legion-marketplace/issues/114)) ([35d07a8](https://github.com/lewk2/ps-legion-marketplace/commit/35d07a89cbf4db2610949db55036b6538ec52524))
* **install:** uninstall through the tools' own commands and a system shell delete ([#118](https://github.com/lewk2/ps-legion-marketplace/issues/118)) ([a3853a1](https://github.com/lewk2/ps-legion-marketplace/commit/a3853a19d0b86d0fa12c71ba3f6d02aa4d1e00bf))
* **launch:** classify interactive modes from skill data ([#347](https://github.com/lewk2/ps-legion-marketplace/issues/347)) ([b067503](https://github.com/lewk2/ps-legion-marketplace/commit/b067503f827737e98129df8e89b226fd1e90d033))
* **limits:** read quota and model failures through the selected skill ([#343](https://github.com/lewk2/ps-legion-marketplace/issues/343)) ([37b8af0](https://github.com/lewk2/ps-legion-marketplace/commit/37b8af0823eedcceffb1e7eed5bdb7c1a234f1eb))
* manual update only; no conductor, no transfer ([#210](https://github.com/lewk2/ps-legion-marketplace/issues/210)) ([9ef3715](https://github.com/lewk2/ps-legion-marketplace/commit/9ef37153272a35659d031e70463b936a20b34bf4))
* **mcp:** emit the bridge answer once ([#422](https://github.com/lewk2/ps-legion-marketplace/issues/422)) ([be8cbbd](https://github.com/lewk2/ps-legion-marketplace/commit/be8cbbd45573c9a1bfd7b20c31750f679ad5a1c8))
* **mcp:** render paged answers in one place ([#435](https://github.com/lewk2/ps-legion-marketplace/issues/435)) ([29079d5](https://github.com/lewk2/ps-legion-marketplace/commit/29079d5b16248287618b45a9d068e0597c7dc548))
* overseer and setup use Python validate and lease ([#72](https://github.com/lewk2/ps-legion-marketplace/issues/72)) ([7fc506c](https://github.com/lewk2/ps-legion-marketplace/commit/7fc506c2d24f41f8ece0e6739c81e2ccdce7cde6))
* **python:** group runtime modules by package ([#88](https://github.com/lewk2/ps-legion-marketplace/issues/88)) ([6b029ac](https://github.com/lewk2/ps-legion-marketplace/commit/6b029acfe6a3d80c9c568a3eaf084009606e3c92))
* **python:** one home for each generic job ([#105](https://github.com/lewk2/ps-legion-marketplace/issues/105)) ([8ac472c](https://github.com/lewk2/ps-legion-marketplace/commit/8ac472c066fc3603173c8efa1411fafe978919f1))
* **python:** one persisted-file lifecycle; fix installer findings ([#113](https://github.com/lewk2/ps-legion-marketplace/issues/113)) ([19538b0](https://github.com/lewk2/ps-legion-marketplace/commit/19538b0341f629f598a3c3750893baa22c64ec98))
* **python:** purification fixes from the milestone 5 review ([#121](https://github.com/lewk2/ps-legion-marketplace/issues/121)) ([244226a](https://github.com/lewk2/ps-legion-marketplace/commit/244226a64dec842eb2461741761ade14a38d2a31))
* **python:** trim overseer sessions, dry runs and unread settings ([#119](https://github.com/lewk2/ps-legion-marketplace/issues/119)) ([d6f5883](https://github.com/lewk2/ps-legion-marketplace/commit/d6f5883222301d9967ff256a95b6b17cb55a65b9))
* **python:** typed limits readers and milestone 2 purification ([#59](https://github.com/lewk2/ps-legion-marketplace/issues/59)) ([7fae00b](https://github.com/lewk2/ps-legion-marketplace/commit/7fae00b111053e98f810968f73be0d05203d99ed))
* **python:** use httpx, filelock and click for generic jobs ([#104](https://github.com/lewk2/ps-legion-marketplace/issues/104)) ([ae2a4a4](https://github.com/lewk2/ps-legion-marketplace/commit/ae2a4a4d283b6cf0a3e9805b761ac3873adb9e1a))
* **python:** use psutil for process parts and clean the launch environment ([#101](https://github.com/lewk2/ps-legion-marketplace/issues/101)) ([892a705](https://github.com/lewk2/ps-legion-marketplace/commit/892a7052f2d6211b74f281e2e4d3c695c1559845))
* **repository:** remove lease commands and report the newest tag ([#408](https://github.com/lewk2/ps-legion-marketplace/issues/408)) ([3f9c92f](https://github.com/lewk2/ps-legion-marketplace/commit/3f9c92f886468e6da789c014779a7856dfc1ea9b))
* **settings:** generate the schema files from the models ([#103](https://github.com/lewk2/ps-legion-marketplace/issues/103)) ([27ff5df](https://github.com/lewk2/ps-legion-marketplace/commit/27ff5dfb50fd0d922a8f5774b6942d06cd7c3259))
* simplify after the one-way refactors ([#363](https://github.com/lewk2/ps-legion-marketplace/issues/363)) ([fc6160a](https://github.com/lewk2/ps-legion-marketplace/commit/fc6160aaf1f6edad905c00ba0fdf67040c179f1a))
* simplify the field reports changes ([#313](https://github.com/lewk2/ps-legion-marketplace/issues/313)) ([4ba9ed7](https://github.com/lewk2/ps-legion-marketplace/commit/4ba9ed703f91562094ec67252ac2390f6081582e))
* **skills:** centralize pending result handling ([#369](https://github.com/lewk2/ps-legion-marketplace/issues/369)) ([80d37e2](https://github.com/lewk2/ps-legion-marketplace/commit/80d37e29674212e479d5f50f52388f37f0614824))
* **skills:** make channel delivery and voice stops explicit ([#377](https://github.com/lewk2/ps-legion-marketplace/issues/377)) ([5b58aed](https://github.com/lewk2/ps-legion-marketplace/commit/5b58aed741fefcb9c893c2c7eeea86828ff0b616))
* **skills:** merge legion-repository into legion-overseer ([#269](https://github.com/lewk2/ps-legion-marketplace/issues/269)) ([1335608](https://github.com/lewk2/ps-legion-marketplace/commit/133560885ca318366d5b0e1dddd6f326ace93035))
* **skills:** order oversight entry and owner decisions ([#378](https://github.com/lewk2/ps-legion-marketplace/issues/378)) ([eaf01e3](https://github.com/lewk2/ps-legion-marketplace/commit/eaf01e38c444a013cf0c42294aee0c23c730ad62))
* **skills:** scope review checks to the brief ([#375](https://github.com/lewk2/ps-legion-marketplace/issues/375)) ([2153228](https://github.com/lewk2/ps-legion-marketplace/commit/2153228106233bbf55feb4dfdb1a904c5333c461))
* **skills:** separate account setup from tool recipes ([#371](https://github.com/lewk2/ps-legion-marketplace/issues/371)) ([44dc7f4](https://github.com/lewk2/ps-legion-marketplace/commit/44dc7f473136121d5c1fdbeb706e0e1d2fd8e569))
* **skills:** separate knowledge lookup from reflection ([#374](https://github.com/lewk2/ps-legion-marketplace/issues/374)) ([3f4493a](https://github.com/lewk2/ps-legion-marketplace/commit/3f4493af17f3cf4ca0be65fd76d0be20f6869f98))
* **skills:** separate owner setup from worker checks ([#368](https://github.com/lewk2/ps-legion-marketplace/issues/368)) ([da4c5a6](https://github.com/lewk2/ps-legion-marketplace/commit/da4c5a620c4efc5a8fd9ada0f597c76a970f936f))
* **skills:** share tool rules and explain local Codex reasoning ([#376](https://github.com/lewk2/ps-legion-marketplace/issues/376)) ([d5834f3](https://github.com/lewk2/ps-legion-marketplace/commit/d5834f3209ef52b856fa0b305e748da5860b57e2))
* **skills:** simplify after the skill audit ([#380](https://github.com/lewk2/ps-legion-marketplace/issues/380)) ([296a253](https://github.com/lewk2/ps-legion-marketplace/commit/296a253f80d7e19751301c152e931d0e88dc27f2))


### Tests

* close milestone 2 second review findings on fences, flaky tests and wording ([#61](https://github.com/lewk2/ps-legion-marketplace/issues/61)) ([4abf8fe](https://github.com/lewk2/ps-legion-marketplace/commit/4abf8fec704be087f5ab49042e068a33670382ff))
* **contained:** identify the supervised writer by start time, not a reusable pid ([#415](https://github.com/lewk2/ps-legion-marketplace/issues/415)) ([eb6364a](https://github.com/lewk2/ps-legion-marketplace/commit/eb6364ae82cf4204ca46326fab05c7f110dd6ce1))
* **dispatch:** wait for Windows runners to release logs ([#356](https://github.com/lewk2/ps-legion-marketplace/issues/356)) ([23e4c58](https://github.com/lewk2/ps-legion-marketplace/commit/23e4c58294572d1733a559d0f06be9b5a29dbacd))
* drop dead fixtures and duplicate tests; fence sockets in pytest ([#123](https://github.com/lewk2/ps-legion-marketplace/issues/123)) ([27dca5b](https://github.com/lewk2/ps-legion-marketplace/commit/27dca5b695fb503e4c2da3a07964748e33b07543))
* fast unit suite, integration after merge and at release ([#203](https://github.com/lewk2/ps-legion-marketplace/issues/203)) ([02f4ac1](https://github.com/lewk2/ps-legion-marketplace/commit/02f4ac1f47d00dea4f7aa83532ee076ff9b4f910))
* fence Git config for every Python test ([#68](https://github.com/lewk2/ps-legion-marketplace/issues/68)) ([bc55d86](https://github.com/lewk2/ps-legion-marketplace/commit/bc55d865c54f90054252395b3755e7c9820de69f))
* **install:** cover the dry-run overseer and the remote bootstrap ([#117](https://github.com/lewk2/ps-legion-marketplace/issues/117)) ([8277be1](https://github.com/lewk2/ps-legion-marketplace/commit/8277be156cdf81ed6fa359cb2285d7425c72d544))
* **integration:** cover repeat install log locks ([#275](https://github.com/lewk2/ps-legion-marketplace/issues/275)) ([3014954](https://github.com/lewk2/ps-legion-marketplace/commit/30149542e2dc796635f60e8ae64df4ee0911b922))
* **integration:** ignore Copilot's runtime log locks ([#256](https://github.com/lewk2/ps-legion-marketplace/issues/256)) ([5f53cfc](https://github.com/lewk2/ps-legion-marketplace/commit/5f53cfc0b27d00845d1b9f446219979ecba32de8))
* **integration:** milestone 3 verbs without pwsh ([#73](https://github.com/lewk2/ps-legion-marketplace/issues/73)) ([b252925](https://github.com/lewk2/ps-legion-marketplace/commit/b252925202d95be012b1b4f5abc095ed4c262439))
* **integration:** prove the first update from 0.17.0 ([#99](https://github.com/lewk2/ps-legion-marketplace/issues/99)) ([7e54cc6](https://github.com/lewk2/ps-legion-marketplace/commit/7e54cc6f990b93849bd4fc9d2b62143f897cc67b))
* **integration:** the integration runner in Python ([#83](https://github.com/lewk2/ps-legion-marketplace/issues/83)) ([252779a](https://github.com/lewk2/ps-legion-marketplace/commit/252779a73ec276699fad6c207f16ecf93bd65fcb))
* **lifecycle:** keep launcher fakes importable in child processes ([#355](https://github.com/lewk2/ps-legion-marketplace/issues/355)) ([5108f5d](https://github.com/lewk2/ps-legion-marketplace/commit/5108f5df3fc558741a0fbd408ab6f197a218bf3d))
* **limits:** steady the Copilot fresh-quota test ([#287](https://github.com/lewk2/ps-legion-marketplace/issues/287)) ([444e75e](https://github.com/lewk2/ps-legion-marketplace/commit/444e75e691cafe550c65646633179143f82fd0bf))
* **limits:** wait for probe child execution to end ([#354](https://github.com/lewk2/ps-legion-marketplace/issues/354)) ([e902986](https://github.com/lewk2/ps-legion-marketplace/commit/e902986ea9b7fbcb8f8521dc4f6889e27082fa14))
* **limits:** wait for the fake CLI to exit in every limits test ([#288](https://github.com/lewk2/ps-legion-marketplace/issues/288)) ([d50f24f](https://github.com/lewk2/ps-legion-marketplace/commit/d50f24f8e082ef4409abae4d8e2a1554ef361b1f))
* **mcp:** stabilize limits tests on Windows ([c0e38e4](https://github.com/lewk2/ps-legion-marketplace/commit/c0e38e43e40f64d47d44f2af08f77b8119764fcb))
* port repository checks to pytest; one root pyproject.toml ([#133](https://github.com/lewk2/ps-legion-marketplace/issues/133)) ([109c13e](https://github.com/lewk2/ps-legion-marketplace/commit/109c13e36809ffc6ebdf074fc1ed52ca88194477))
* **python:** audit what the plugin and the app copy ship ([#116](https://github.com/lewk2/ps-legion-marketplace/issues/116)) ([ce75789](https://github.com/lewk2/ps-legion-marketplace/commit/ce757891069b3ea838ac73a47c247a89d57c13f5))
* **python:** fence the real user PATH in every test ([#95](https://github.com/lewk2/ps-legion-marketplace/issues/95)) ([a4028ce](https://github.com/lewk2/ps-legion-marketplace/commit/a4028ce7c5f71004210990477236dc96f702b22d))
* **remote:** keep worker tests independent of Legion's version ([#231](https://github.com/lewk2/ps-legion-marketplace/issues/231)) ([7ef424e](https://github.com/lewk2/ps-legion-marketplace/commit/7ef424e279ddcb7d8cff532bcd4a5b3d17089fea))
* run pytest in parallel ([#135](https://github.com/lewk2/ps-legion-marketplace/issues/135)) ([5790fa0](https://github.com/lewk2/ps-legion-marketplace/commit/5790fa06d20714af82864716ca6dca5fcf6ea5d3))
* run the gate without PowerShell 7 ([#240](https://github.com/lewk2/ps-legion-marketplace/issues/240)) ([bd58102](https://github.com/lewk2/ps-legion-marketplace/commit/bd581028ae2e5c7d127cb84e3e5be6cf48ed8b34))
* run the install.ps1 bootstrap tests in pytest ([#176](https://github.com/lewk2/ps-legion-marketplace/issues/176)) ([f181143](https://github.com/lewk2/ps-legion-marketplace/commit/f181143816e2d888a76dc2684949cb657093cdf4))
* **skills:** reject links into another skill's private files ([#379](https://github.com/lewk2/ps-legion-marketplace/issues/379)) ([8ea50cf](https://github.com/lewk2/ps-legion-marketplace/commit/8ea50cf5c90157778842418187faead9c99342e0))
* **skills:** validate packaged links and anchors and retire size gates ([#365](https://github.com/lewk2/ps-legion-marketplace/issues/365)) ([05ad632](https://github.com/lewk2/ps-legion-marketplace/commit/05ad63258a7da2e146129f3e8ce83206d6cfbf50))
* stabilise two flaky Windows tests ([#137](https://github.com/lewk2/ps-legion-marketplace/issues/137)) ([c0e38e4](https://github.com/lewk2/ps-legion-marketplace/commit/c0e38e43e40f64d47d44f2af08f77b8119764fcb))
* steady the dispatch attention tests on slow runners ([#273](https://github.com/lewk2/ps-legion-marketplace/issues/273)) ([d971674](https://github.com/lewk2/ps-legion-marketplace/commit/d97167495f4e84fd7511f85e4394fbfa42e94967))
* steady the remote probe tests under parallel load ([#271](https://github.com/lewk2/ps-legion-marketplace/issues/271)) ([184dca5](https://github.com/lewk2/ps-legion-marketplace/commit/184dca570c11dd4b4553a56cc6dc994f6219c86e))
* **stop:** keep the launcher test off real process ids ([#257](https://github.com/lewk2/ps-legion-marketplace/issues/257)) ([71447c3](https://github.com/lewk2/ps-legion-marketplace/commit/71447c30d7264cca708fa532a892bab52bf7ae08))
* tolerate same-tick process starts in the chain test ([30e9a0a](https://github.com/lewk2/ps-legion-marketplace/commit/30e9a0a05e6265a6e16ca2e172c9d0f8f672b52e))
* **tools:** capture current clients and rehearse adding a fourth ([#334](https://github.com/lewk2/ps-legion-marketplace/issues/334)) ([6d49c03](https://github.com/lewk2/ps-legion-marketplace/commit/6d49c032b2eed853ddc68b97ca98acb5ac8b7646))
* **turn-end:** isolate the combined stop reason from host processes ([#290](https://github.com/lewk2/ps-legion-marketplace/issues/290)) ([9af4dcb](https://github.com/lewk2/ps-legion-marketplace/commit/9af4dcb319283e92783c537f81bde952cc8495c9))
* use the system temp folder ([#226](https://github.com/lewk2/ps-legion-marketplace/issues/226)) ([124cc6b](https://github.com/lewk2/ps-legion-marketplace/commit/124cc6bfd421dc752aaca94fd33d5e1ef38a4cbb))
* wait for Windows dispatch processes to exit ([#308](https://github.com/lewk2/ps-legion-marketplace/issues/308)) ([20aa60c](https://github.com/lewk2/ps-legion-marketplace/commit/20aa60c567f8fa619cc1dd8edaf8c39059e1cc70))

## [0.49.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.49.0...v0.49.1) (2026-12-17)


### Fixes

* **install:** lock cryptography with a Windows ARM64 wheel ([#388](https://github.com/BlackGad/ps-legion-marketplace/issues/388)) ([11acfdf](https://github.com/BlackGad/ps-legion-marketplace/commit/11acfdf9e5249d46eb208942e87631b4223ff019))

## [0.49.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.48.2...v0.49.0) (2026-12-17)


### Features

* **dispatch:** refuse tools without the member role ([#385](https://github.com/BlackGad/ps-legion-marketplace/issues/385)) ([c0ae418](https://github.com/BlackGad/ps-legion-marketplace/commit/c0ae418df91280bdaa8fd926f84a62f0e88a1c77))
* **launcher:** offer only accounts that can oversee ([#386](https://github.com/BlackGad/ps-legion-marketplace/issues/386)) ([6a5d295](https://github.com/BlackGad/ps-legion-marketplace/commit/6a5d2955e72da38aca1e26e7f87a9faa8e626174))
* **strategy:** render the roadmap and closing progress in goals list ([#382](https://github.com/BlackGad/ps-legion-marketplace/issues/382)) ([b2f9c1d](https://github.com/BlackGad/ps-legion-marketplace/commit/b2f9c1d12bd24b954e7c336a1a32d5425d36c8c0))
* **tools:** declare and validate tool roles ([#383](https://github.com/BlackGad/ps-legion-marketplace/issues/383)) ([9c29ce4](https://github.com/BlackGad/ps-legion-marketplace/commit/9c29ce4c014c5f4736130ddda52084d5c6d2d835))


### Documentation

* **overseer:** relay the recorded roadmap unchanged for where requests ([#381](https://github.com/BlackGad/ps-legion-marketplace/issues/381)) ([d5f6dbf](https://github.com/BlackGad/ps-legion-marketplace/commit/d5f6dbf4e932eb1f1287bf8228958ada1a288971))

## [0.48.2](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.48.1...v0.48.2) (2026-12-16)


### Fixes

* **skills:** respect member strategy access by capability ([#373](https://github.com/BlackGad/ps-legion-marketplace/issues/373)) ([e02c83c](https://github.com/BlackGad/ps-legion-marketplace/commit/e02c83c4f1571cd885062bf322d4f4f3d8e369b8))
* **skills:** respect placement rules and verified capabilities ([#370](https://github.com/BlackGad/ps-legion-marketplace/issues/370)) ([cc74e77](https://github.com/BlackGad/ps-legion-marketplace/commit/cc74e779883f4fd91423b06a3bb868fefcbf25f1))


### Refactoring

* **skills:** centralize pending result handling ([#369](https://github.com/BlackGad/ps-legion-marketplace/issues/369)) ([80d37e2](https://github.com/BlackGad/ps-legion-marketplace/commit/80d37e29674212e479d5f50f52388f37f0614824))
* **skills:** order oversight entry and owner decisions ([#378](https://github.com/BlackGad/ps-legion-marketplace/issues/378)) ([eaf01e3](https://github.com/BlackGad/ps-legion-marketplace/commit/eaf01e38c444a013cf0c42294aee0c23c730ad62))
* **skills:** scope review checks to the brief ([#375](https://github.com/BlackGad/ps-legion-marketplace/issues/375)) ([2153228](https://github.com/BlackGad/ps-legion-marketplace/commit/2153228106233bbf55feb4dfdb1a904c5333c461))
* **skills:** separate account setup from tool recipes ([#371](https://github.com/BlackGad/ps-legion-marketplace/issues/371)) ([44dc7f4](https://github.com/BlackGad/ps-legion-marketplace/commit/44dc7f473136121d5c1fdbeb706e0e1d2fd8e569))
* **skills:** separate knowledge lookup from reflection ([#374](https://github.com/BlackGad/ps-legion-marketplace/issues/374)) ([3f4493a](https://github.com/BlackGad/ps-legion-marketplace/commit/3f4493af17f3cf4ca0be65fd76d0be20f6869f98))
* **skills:** separate owner setup from worker checks ([#368](https://github.com/BlackGad/ps-legion-marketplace/issues/368)) ([da4c5a6](https://github.com/BlackGad/ps-legion-marketplace/commit/da4c5a620c4efc5a8fd9ada0f597c76a970f936f))
* **skills:** share tool rules and explain local Codex reasoning ([#376](https://github.com/BlackGad/ps-legion-marketplace/issues/376)) ([d5834f3](https://github.com/BlackGad/ps-legion-marketplace/commit/d5834f3209ef52b856fa0b305e748da5860b57e2))


### Tests

* **skills:** validate packaged links and anchors and retire size gates ([#365](https://github.com/BlackGad/ps-legion-marketplace/issues/365)) ([05ad632](https://github.com/BlackGad/ps-legion-marketplace/commit/05ad63258a7da2e146129f3e8ce83206d6cfbf50))

## [0.48.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.48.0...v0.48.1) (2026-12-16)


### Fixes

* **distribution:** allow packaged channel tool references ([#364](https://github.com/BlackGad/ps-legion-marketplace/issues/364)) ([06586db](https://github.com/BlackGad/ps-legion-marketplace/commit/06586db88c562a3cf721694183a8932727015dbe))


### Refactoring

* **channels:** keep each CLI's channel integration in the channel skill ([#360](https://github.com/BlackGad/ps-legion-marketplace/issues/360)) ([042f33e](https://github.com/BlackGad/ps-legion-marketplace/commit/042f33ee189ed26f1b5d0f9f72df3e33121cccc6))
* simplify after the one-way refactors ([#363](https://github.com/BlackGad/ps-legion-marketplace/issues/363)) ([fc6160a](https://github.com/BlackGad/ps-legion-marketplace/commit/fc6160aaf1f6edad905c00ba0fdf67040c179f1a))

## [0.48.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.47.0...v0.48.0) (2026-12-16)


### Features

* **hooks:** generate native startup files from skill templates ([#351](https://github.com/BlackGad/ps-legion-marketplace/issues/351)) ([fad2713](https://github.com/BlackGad/ps-legion-marketplace/commit/fad2713bcb48681b05dd3c14752721907dd3c376))
* **tools:** recognize packaged CLIs in both packs and status ([#338](https://github.com/BlackGad/ps-legion-marketplace/issues/338)) ([10cd63f](https://github.com/BlackGad/ps-legion-marketplace/commit/10cd63f86316670a8a6e7478500677326e9f3e7e))
* **workers:** check placement and version before launch ([#339](https://github.com/BlackGad/ps-legion-marketplace/issues/339)) ([8f072a2](https://github.com/BlackGad/ps-legion-marketplace/commit/8f072a24c953872de22d066a4a72e2fcd58f7877))


### Fixes

* **accounts:** isolate launch and probe environments ([#340](https://github.com/BlackGad/ps-legion-marketplace/issues/340)) ([b6f556d](https://github.com/BlackGad/ps-legion-marketplace/commit/b6f556de217387b11cb6d17ca48ec6170e44e013))
* **accounts:** verify sign-in before quota and clear pins on removal ([#342](https://github.com/BlackGad/ps-legion-marketplace/issues/342)) ([3f0f202](https://github.com/BlackGad/ps-legion-marketplace/commit/3f0f2021ae1b79340245df3fc1584c482e1713c8))
* **dispatch:** collect Windows runs with read-only hardlinks ([#336](https://github.com/BlackGad/ps-legion-marketplace/issues/336)) ([919632e](https://github.com/BlackGad/ps-legion-marketplace/commit/919632e065312d426f6bb062a2a25d3f3a33847e))
* **launch:** resume only the recorded session ([#349](https://github.com/BlackGad/ps-legion-marketplace/issues/349)) ([f6fe699](https://github.com/BlackGad/ps-legion-marketplace/commit/f6fe69972c9b78bc772205a5b1487cd5a388b23f))
* **lease:** resolve conversation identity consistently ([#348](https://github.com/BlackGad/ps-legion-marketplace/issues/348)) ([3281a24](https://github.com/BlackGad/ps-legion-marketplace/commit/3281a24b50ada1e8cc49dfb505d9ac6c582eaa44))
* **limits:** keep the quota result when temporary cleanup fails ([#352](https://github.com/BlackGad/ps-legion-marketplace/issues/352)) ([17fa893](https://github.com/BlackGad/ps-legion-marketplace/commit/17fa8933a9b583e472f3bf0593aeda9bc25dab8d))
* repair process tests broken by the one-way refactors ([17fa893](https://github.com/BlackGad/ps-legion-marketplace/commit/17fa8933a9b583e472f3bf0593aeda9bc25dab8d))


### Documentation

* make the stress workflow an on-demand diagnostic ([#359](https://github.com/BlackGad/ps-legion-marketplace/issues/359)) ([f1e034e](https://github.com/BlackGad/ps-legion-marketplace/commit/f1e034e35b9f65a799987b38811dc0d4bbc345ea))
* **tools:** add a spec for adding a new CLI ([#353](https://github.com/BlackGad/ps-legion-marketplace/issues/353)) ([7541129](https://github.com/BlackGad/ps-legion-marketplace/commit/7541129072bdaaf80a9a1ee16c7a4bc109a60b2c))


### Refactoring

* **accounts:** prepare profiles from skill formats ([#341](https://github.com/BlackGad/ps-legion-marketplace/issues/341)) ([9a669f4](https://github.com/BlackGad/ps-legion-marketplace/commit/9a669f4a8b718962906f8ef8b22a7a336227ceb7))
* **foundry:** select provider recipes from packaged skills ([#345](https://github.com/BlackGad/ps-legion-marketplace/issues/345)) ([95f5d43](https://github.com/BlackGad/ps-legion-marketplace/commit/95f5d43dda008d8774b48f31258d4e2e88314a2a))
* **install:** discover plugin origin and installed copies through skills ([#350](https://github.com/BlackGad/ps-legion-marketplace/issues/350)) ([bdddade](https://github.com/BlackGad/ps-legion-marketplace/commit/bdddade5019d6645c71cfe90dc3257849f3ca35a))
* **launch:** classify interactive modes from skill data ([#347](https://github.com/BlackGad/ps-legion-marketplace/issues/347)) ([b067503](https://github.com/BlackGad/ps-legion-marketplace/commit/b067503f827737e98129df8e89b226fd1e90d033))
* **limits:** read quota and model failures through the selected skill ([#343](https://github.com/BlackGad/ps-legion-marketplace/issues/343)) ([37b8af0](https://github.com/BlackGad/ps-legion-marketplace/commit/37b8af0823eedcceffb1e7eed5bdb7c1a234f1eb))


### Tests

* **dispatch:** wait for Windows runners to release logs ([#356](https://github.com/BlackGad/ps-legion-marketplace/issues/356)) ([23e4c58](https://github.com/BlackGad/ps-legion-marketplace/commit/23e4c58294572d1733a559d0f06be9b5a29dbacd))
* **lifecycle:** keep launcher fakes importable in child processes ([#355](https://github.com/BlackGad/ps-legion-marketplace/issues/355)) ([5108f5d](https://github.com/BlackGad/ps-legion-marketplace/commit/5108f5df3fc558741a0fbd408ab6f197a218bf3d))
* **limits:** wait for probe child execution to end ([#354](https://github.com/BlackGad/ps-legion-marketplace/issues/354)) ([e902986](https://github.com/BlackGad/ps-legion-marketplace/commit/e902986ea9b7fbcb8f8521dc4f6889e27082fa14))
* **tools:** capture current clients and rehearse adding a fourth ([#334](https://github.com/BlackGad/ps-legion-marketplace/issues/334)) ([6d49c03](https://github.com/BlackGad/ps-legion-marketplace/commit/6d49c032b2eed853ddc68b97ca98acb5ac8b7646))

## [0.47.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.46.0...v0.47.0) (2026-12-14)


### Features

* **container:** admit Copilot in containers ([#331](https://github.com/BlackGad/ps-legion-marketplace/issues/331)) ([00e6c92](https://github.com/BlackGad/ps-legion-marketplace/commit/00e6c92e9005f6b445530f4877bd6459671321f8))
* **container:** Copilot image ([#325](https://github.com/BlackGad/ps-legion-marketplace/issues/325)) ([f3662ea](https://github.com/BlackGad/ps-legion-marketplace/commit/f3662eadb90e95cc542a5d96e137e516d62e817b))
* **copilot:** login check and identity pin ([#323](https://github.com/BlackGad/ps-legion-marketplace/issues/323)) ([89162cb](https://github.com/BlackGad/ps-legion-marketplace/commit/89162cb69ef55935b6796c02fb50f3d46e3da9d2))
* **copilot:** name and reopen the exact session locally ([#329](https://github.com/BlackGad/ps-legion-marketplace/issues/329)) ([8730c66](https://github.com/BlackGad/ps-legion-marketplace/commit/8730c6631278ea2b7b4c31fdf41b59edf3ec747f))
* **copilot:** require CLI 1.0.125 and filter the environment ([#322](https://github.com/BlackGad/ps-legion-marketplace/issues/322)) ([4c18d21](https://github.com/BlackGad/ps-legion-marketplace/commit/4c18d21408eda0b79a84ef0dc9fa98a6456e7215))
* **overseer:** name Claude sessions after the Guardian and repository ([#321](https://github.com/BlackGad/ps-legion-marketplace/issues/321)) ([edb519d](https://github.com/BlackGad/ps-legion-marketplace/commit/edb519d751bb603ecf92e2e8a9aa6b40c92f8e8a))
* **remote:** Copilot sign-in, login check and reopen on SSH, refused until proven ([#330](https://github.com/BlackGad/ps-legion-marketplace/issues/330)) ([536c4e0](https://github.com/BlackGad/ps-legion-marketplace/commit/536c4e045a476800722a7c4fe55653add8d535a0))
* **remote:** deploy Copilot with --tool copilot ([#326](https://github.com/BlackGad/ps-legion-marketplace/issues/326)) ([7100fd5](https://github.com/BlackGad/ps-legion-marketplace/commit/7100fd5abceed6761f164239b2544ab62e790ef3))
* **remote:** exchange protocol 5 with Copilot inventory ([#324](https://github.com/BlackGad/ps-legion-marketplace/issues/324)) ([9398083](https://github.com/BlackGad/ps-legion-marketplace/commit/93980830ff132dc3c08804834574f0170eeea053))


### Fixes

* **accounts:** add a container account from the home folder ([#317](https://github.com/BlackGad/ps-legion-marketplace/issues/317)) ([79c4f9e](https://github.com/BlackGad/ps-legion-marketplace/commit/79c4f9ea286d45f7a8c161989fa092a752f83618))
* **copilot:** grant the run folder with --add-dir ([#318](https://github.com/BlackGad/ps-legion-marketplace/issues/318)) ([afcc1cc](https://github.com/BlackGad/ps-legion-marketplace/commit/afcc1cc46a314dcaee8821e9cdf318698af5b413))
* **dispatch:** say when a model is not available ([#319](https://github.com/BlackGad/ps-legion-marketplace/issues/319)) ([cb91cb6](https://github.com/BlackGad/ps-legion-marketplace/commit/cb91cb62f4d8d01b60b4cdc93d8c3d4b1d753ae2))
* **goals:** refuse an unreadable task folder before finishing ([#315](https://github.com/BlackGad/ps-legion-marketplace/issues/315)) ([c90bf49](https://github.com/BlackGad/ps-legion-marketplace/commit/c90bf49b31f802834ca6bc18ffb27e1248da0583))
* **remote:** restore the process tests after the Copilot login check ([#332](https://github.com/BlackGad/ps-legion-marketplace/issues/332)) ([95ea525](https://github.com/BlackGad/ps-legion-marketplace/commit/95ea52579f7c8b5e593f685ff59e1a18a1441dcc))
* **tests:** resolve leftover merge markers in the account tests ([#328](https://github.com/BlackGad/ps-legion-marketplace/issues/328)) ([b9e4479](https://github.com/BlackGad/ps-legion-marketplace/commit/b9e4479feb0e065a772b5dfacfee01855bc472f7))


### Documentation

* **design:** Copilot in every placement ([#320](https://github.com/BlackGad/ps-legion-marketplace/issues/320)) ([1d2b2d6](https://github.com/BlackGad/ps-legion-marketplace/commit/1d2b2d6fb0528c72b1c12ed6b9981ffe69e3785b))
* **skills:** members run tracked checks ([#316](https://github.com/BlackGad/ps-legion-marketplace/issues/316)) ([051e0fc](https://github.com/BlackGad/ps-legion-marketplace/commit/051e0fca25056cf0b55ec122ab24425f69800de4))


### Refactoring

* **container:** read the account variable from configEnv; Copilot guest probe ([#327](https://github.com/BlackGad/ps-legion-marketplace/issues/327)) ([0e76b62](https://github.com/BlackGad/ps-legion-marketplace/commit/0e76b62a45f1c67c53726eaf7a48dc35dc4b1d92))
* **copilot:** keep Copilot rules in its skill ([#333](https://github.com/BlackGad/ps-legion-marketplace/issues/333)) ([329817f](https://github.com/BlackGad/ps-legion-marketplace/commit/329817facbfcc07e9d8e816b9bf736aafa23f016))
* simplify the field reports changes ([#313](https://github.com/BlackGad/ps-legion-marketplace/issues/313)) ([4ba9ed7](https://github.com/BlackGad/ps-legion-marketplace/commit/4ba9ed703f91562094ec67252ac2390f6081582e))

## [0.46.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.45.0...v0.46.0) (2026-12-13)


### Features

* **dispatch:** review creates its own checkout ([#305](https://github.com/BlackGad/ps-legion-marketplace/issues/305)) ([627208d](https://github.com/BlackGad/ps-legion-marketplace/commit/627208d6ce0988f95eac22144b54422c398dc74e))
* **goals:** move items by id and revision ([#299](https://github.com/BlackGad/ps-legion-marketplace/issues/299)) ([f7f0e01](https://github.com/BlackGad/ps-legion-marketplace/commit/f7f0e0100484d8d6d043292afc69719374f7dcd8))
* **goals:** move planned work straight to done ([#307](https://github.com/BlackGad/ps-legion-marketplace/issues/307)) ([c8a7bef](https://github.com/BlackGad/ps-legion-marketplace/commit/c8a7bef443547a1022eb9d4902e7009b1291bb2b))
* **mcp:** show the title limit in the goals schema ([#303](https://github.com/BlackGad/ps-legion-marketplace/issues/303)) ([8b4af83](https://github.com/BlackGad/ps-legion-marketplace/commit/8b4af83194baf6bfe270dc8009a81465ac883fe3))
* **skills:** plan and build from the repository's design ([#312](https://github.com/BlackGad/ps-legion-marketplace/issues/312)) ([9af9aa4](https://github.com/BlackGad/ps-legion-marketplace/commit/9af9aa4dde0bcd8576d3b8074af35340ddc546fb))


### Fixes

* **dispatch:** keep member commits made on another branch ([#306](https://github.com/BlackGad/ps-legion-marketplace/issues/306)) ([15780fa](https://github.com/BlackGad/ps-legion-marketplace/commit/15780fae2d8596659ad24c1fd2a05dfb237fadc0))
* **dispatch:** refuse brief paths the member cannot see ([#298](https://github.com/BlackGad/ps-legion-marketplace/issues/298)) ([197c3b7](https://github.com/BlackGad/ps-legion-marketplace/commit/197c3b771f461aaa083154c1207ff46dbf10bd5a))
* **inbox:** read only the leased repository's inbox ([#302](https://github.com/BlackGad/ps-legion-marketplace/issues/302)) ([a09ae6c](https://github.com/BlackGad/ps-legion-marketplace/commit/a09ae6cbf092fff5510963e1940f2c2f809f79ea))
* **turn-end:** recognise Copilot's real agentStop payload ([#292](https://github.com/BlackGad/ps-legion-marketplace/issues/292)) ([5fe710e](https://github.com/BlackGad/ps-legion-marketplace/commit/5fe710e21ae63dbf181944c6e0e7f8f57094b0ad))
* **update:** remind to relaunch open sessions ([#304](https://github.com/BlackGad/ps-legion-marketplace/issues/304)) ([f16ce35](https://github.com/BlackGad/ps-legion-marketplace/commit/f16ce35e2fd1ff5e09b2b13c2f2f5e3cdf2ca785))
* **update:** warn when members are still running ([#301](https://github.com/BlackGad/ps-legion-marketplace/issues/301)) ([b0b31cb](https://github.com/BlackGad/ps-legion-marketplace/commit/b0b31cbf6879ac459fbd0629dbaf1a06f8e3bf0e))


### Documentation

* **knowledge:** add the System Coherence method ([#311](https://github.com/BlackGad/ps-legion-marketplace/issues/311)) ([0d281a2](https://github.com/BlackGad/ps-legion-marketplace/commit/0d281a2ac00c9813337d122591c6d2a04eb0363d))
* **readme:** add hints from real use ([#293](https://github.com/BlackGad/ps-legion-marketplace/issues/293)) ([1fa357b](https://github.com/BlackGad/ps-legion-marketplace/commit/1fa357b8d1909a058785e63eb2d1fa841b6b7a08))
* **skills:** named APIs, size check, check command, handoff appends ([#300](https://github.com/BlackGad/ps-legion-marketplace/issues/300)) ([faee54c](https://github.com/BlackGad/ps-legion-marketplace/commit/faee54c187bc29627ba475aa77a40dfa60b6e824))
* **skills:** reviewable pull requests, ruling scope and diagrams ([#295](https://github.com/BlackGad/ps-legion-marketplace/issues/295)) ([2b556bf](https://github.com/BlackGad/ps-legion-marketplace/commit/2b556bf1012df86c7efb52154bf271edc20ff66b))


### Refactoring

* **context:** simplify pack and takeover ([#296](https://github.com/BlackGad/ps-legion-marketplace/issues/296)) ([27afd53](https://github.com/BlackGad/ps-legion-marketplace/commit/27afd53acf101f7530429fa696299dd07527952c))


### Tests

* wait for Windows dispatch processes to exit ([#308](https://github.com/BlackGad/ps-legion-marketplace/issues/308)) ([20aa60c](https://github.com/BlackGad/ps-legion-marketplace/commit/20aa60c567f8fa619cc1dd8edaf8c39059e1cc70))

## [0.45.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.44.2...v0.45.0) (2026-12-12)


### Features

* **context:** build the pack file ([#282](https://github.com/BlackGad/ps-legion-marketplace/issues/282)) ([6893fee](https://github.com/BlackGad/ps-legion-marketplace/commit/6893fee763388c7806a988c5a4639505e571cd98))
* **context:** deliver the pack at session start and lease take ([#285](https://github.com/BlackGad/ps-legion-marketplace/issues/285)) ([04cce1b](https://github.com/BlackGad/ps-legion-marketplace/commit/04cce1b6c7838853bc20837c8759d4c56f0012e0))
* **dispatch:** put the member pack in the staged brief ([#284](https://github.com/BlackGad/ps-legion-marketplace/issues/284)) ([5b787c6](https://github.com/BlackGad/ps-legion-marketplace/commit/5b787c67d1bc2499b2daa4162ba6c0af7566e331))
* **limits:** show limits on dispatch close and in the takeover brief ([#283](https://github.com/BlackGad/ps-legion-marketplace/issues/283)) ([4e42863](https://github.com/BlackGad/ps-legion-marketplace/commit/4e4286374c82a745b5092bf51318b02e8c7fd406))
* **overseer:** read owner files from the context pack ([#291](https://github.com/BlackGad/ps-legion-marketplace/issues/291)) ([7a607a4](https://github.com/BlackGad/ps-legion-marketplace/commit/7a607a4a32b9a0dec57066cb559a6a6fe11bf426))
* **remember:** personal repository notes, overrides and audiences ([#270](https://github.com/BlackGad/ps-legion-marketplace/issues/270)) ([c910bb8](https://github.com/BlackGad/ps-legion-marketplace/commit/c910bb82c6814e4ec3456c681f06a1e0be7bef68))


### Fixes

* **run:** treat EPERM from an exiting process group as gone ([#280](https://github.com/BlackGad/ps-legion-marketplace/issues/280)) ([b13bb69](https://github.com/BlackGad/ps-legion-marketplace/commit/b13bb6909b681c2b886032d1c2493278e263e404))
* **skills:** never block the session with a question dialog ([#277](https://github.com/BlackGad/ps-legion-marketplace/issues/277)) ([94b34bc](https://github.com/BlackGad/ps-legion-marketplace/commit/94b34bc01b05388fe0cb202dc335b54264a26354))
* **telegram:** Legion finishes pairing itself ([#279](https://github.com/BlackGad/ps-legion-marketplace/issues/279)) ([d909235](https://github.com/BlackGad/ps-legion-marketplace/commit/d9092354eecff69d0210ccad621b490bf4ebc843))


### Refactoring

* **skills:** merge legion-repository into legion-overseer ([#269](https://github.com/BlackGad/ps-legion-marketplace/issues/269)) ([1335608](https://github.com/BlackGad/ps-legion-marketplace/commit/133560885ca318366d5b0e1dddd6f326ace93035))


### Tests

* **integration:** cover repeat install log locks ([#275](https://github.com/BlackGad/ps-legion-marketplace/issues/275)) ([3014954](https://github.com/BlackGad/ps-legion-marketplace/commit/30149542e2dc796635f60e8ae64df4ee0911b922))
* **limits:** steady the Copilot fresh-quota test ([#287](https://github.com/BlackGad/ps-legion-marketplace/issues/287)) ([444e75e](https://github.com/BlackGad/ps-legion-marketplace/commit/444e75e691cafe550c65646633179143f82fd0bf))
* **limits:** wait for the fake CLI to exit in every limits test ([#288](https://github.com/BlackGad/ps-legion-marketplace/issues/288)) ([d50f24f](https://github.com/BlackGad/ps-legion-marketplace/commit/d50f24f8e082ef4409abae4d8e2a1554ef361b1f))
* steady the dispatch attention tests on slow runners ([#273](https://github.com/BlackGad/ps-legion-marketplace/issues/273)) ([d971674](https://github.com/BlackGad/ps-legion-marketplace/commit/d97167495f4e84fd7511f85e4394fbfa42e94967))
* **turn-end:** isolate the combined stop reason from host processes ([#290](https://github.com/BlackGad/ps-legion-marketplace/issues/290)) ([9af4dcb](https://github.com/BlackGad/ps-legion-marketplace/commit/9af4dcb319283e92783c537f81bde952cc8495c9))

## [0.44.2](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.44.1...v0.44.2) (2026-12-12)


### Fixes

* **launcher:** Guardian onboarding asks the name and lists channels ([#267](https://github.com/BlackGad/ps-legion-marketplace/issues/267)) ([5503299](https://github.com/BlackGad/ps-legion-marketplace/commit/55032996238e2e002be3ca1298c44087c9eb274e))


### Tests

* steady the remote probe tests under parallel load ([#271](https://github.com/BlackGad/ps-legion-marketplace/issues/271)) ([184dca5](https://github.com/BlackGad/ps-legion-marketplace/commit/184dca570c11dd4b4553a56cc6dc994f6219c86e))

## [0.44.1](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.44.0...v0.44.1) (2026-12-12)


### Fixes

* **dispatch:** collect a run that left read-only folders ([#258](https://github.com/BlackGad/ps-legion-marketplace/issues/258)) ([1f70483](https://github.com/BlackGad/ps-legion-marketplace/commit/1f7048343dea732c3ed8f0fcafce3374f1013dd7))
* **remote:** closing fixes for the remote worker milestone ([#265](https://github.com/BlackGad/ps-legion-marketplace/issues/265)) ([a3928be](https://github.com/BlackGad/ps-legion-marketplace/commit/a3928be280c578701beff0fb86ddfec403a398e3))


### Documentation

* **skills:** one home for conflicting skill rules ([#259](https://github.com/BlackGad/ps-legion-marketplace/issues/259)) ([bc80c6d](https://github.com/BlackGad/ps-legion-marketplace/commit/bc80c6d0ae3a6c9a18177587fe1ecc2a71b4edb6))


### Tests

* **stop:** keep the launcher test off real process ids ([#257](https://github.com/BlackGad/ps-legion-marketplace/issues/257)) ([71447c3](https://github.com/BlackGad/ps-legion-marketplace/commit/71447c30d7264cca708fa532a892bab52bf7ae08))

## [0.44.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.43.0...v0.44.0) (2026-12-11)


### Features

* **limits:** show limits as bars by default ([#247](https://github.com/BlackGad/ps-legion-marketplace/issues/247)) ([f064f2f](https://github.com/BlackGad/ps-legion-marketplace/commit/f064f2fd333d0bc40de99d50ff08d5cdffc315a4))


### Fixes

* clarify SSH worker onboarding ([#242](https://github.com/BlackGad/ps-legion-marketplace/issues/242)) ([8dc4ec3](https://github.com/BlackGad/ps-legion-marketplace/commit/8dc4ec36b9b3703bf676a80455ffe1a5fddbb47e))
* **limits:** show self-hosted Codex providers as no limit ([#254](https://github.com/BlackGad/ps-legion-marketplace/issues/254)) ([0b0a9f1](https://github.com/BlackGad/ps-legion-marketplace/commit/0b0a9f1b70b50f3a233f4fa8ffe9e7c9a244b0ac))
* **limits:** show which accounts share one subscription ([#246](https://github.com/BlackGad/ps-legion-marketplace/issues/246)) ([9af814e](https://github.com/BlackGad/ps-legion-marketplace/commit/9af814eb10a7368cdabb5550c7554e4138bf8809))
* **overseer:** route work by placement rules and machine capabilities ([#248](https://github.com/BlackGad/ps-legion-marketplace/issues/248)) ([67af0be](https://github.com/BlackGad/ps-legion-marketplace/commit/67af0be31eb95ad3898faed4f8c1f8c782db714d))
* **remote:** prepare Python on a fresh Windows worker ([#243](https://github.com/BlackGad/ps-legion-marketplace/issues/243)) ([5898d99](https://github.com/BlackGad/ps-legion-marketplace/commit/5898d994cff80c69cc6376ec50d0a907ba673dd0))


### Documentation

* add a MacBook and DGX Spark setup card ([#255](https://github.com/BlackGad/ps-legion-marketplace/issues/255)) ([73f43b9](https://github.com/BlackGad/ps-legion-marketplace/commit/73f43b9c8eb7beb06493fa4f1133c54dc742fc63))
* match the author's setup card to their story ([#253](https://github.com/BlackGad/ps-legion-marketplace/issues/253)) ([b4013a0](https://github.com/BlackGad/ps-legion-marketplace/commit/b4013a0e5741c662d48ea1c84cfe94b55215d339))
* quick start hints for remote PC setup ([#245](https://github.com/BlackGad/ps-legion-marketplace/issues/245)) ([206bc35](https://github.com/BlackGad/ps-legion-marketplace/commit/206bc3555e55542a254f77d9340cacc8e5d4ab2b))
* setups that work ([#252](https://github.com/BlackGad/ps-legion-marketplace/issues/252)) ([a4d2390](https://github.com/BlackGad/ps-legion-marketplace/commit/a4d239062de0b30f3bbdcca80fcf7c47c5772a60))


### Tests

* **integration:** ignore Copilot's runtime log locks ([#256](https://github.com/BlackGad/ps-legion-marketplace/issues/256)) ([5f53cfc](https://github.com/BlackGad/ps-legion-marketplace/commit/5f53cfc0b27d00845d1b9f446219979ecba32de8))

## [0.43.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.42.0...v0.43.0) (2026-12-11)


### Features

* **remote:** scripts and guides to prepare Windows and Linux workers ([#239](https://github.com/BlackGad/ps-legion-marketplace/issues/239)) ([9f63db6](https://github.com/BlackGad/ps-legion-marketplace/commit/9f63db69769d9c227c49ef700c88a0917df80a9b))


### Fixes

* **remote:** reach Windows, Linux and macOS workers from any host ([#238](https://github.com/BlackGad/ps-legion-marketplace/issues/238)) ([4b45228](https://github.com/BlackGad/ps-legion-marketplace/commit/4b45228fb640b92b70f7cf53ff883083c0377ee8))


### Speed

* **update:** list only Legion's marketplace for Codex ([#237](https://github.com/BlackGad/ps-legion-marketplace/issues/237)) ([c65e38e](https://github.com/BlackGad/ps-legion-marketplace/commit/c65e38e67ab039bd63b3cb33120a58fe213e629e))


### Tests

* run the gate without PowerShell 7 ([#240](https://github.com/BlackGad/ps-legion-marketplace/issues/240)) ([bd58102](https://github.com/BlackGad/ps-legion-marketplace/commit/bd581028ae2e5c7d127cb84e3e5be6cf48ed8b34))

## [0.42.0](https://github.com/BlackGad/ps-legion-marketplace/compare/v0.41.0...v0.42.0) (2026-12-11)


### Features

* **dispatch:** record each run's intent ([#235](https://github.com/BlackGad/ps-legion-marketplace/issues/235)) ([1a9a7f5](https://github.com/BlackGad/ps-legion-marketplace/commit/1a9a7f5458f4858576d37919971fa1fe8da2d852))
* **status:** list recently closed dispatches ([#232](https://github.com/BlackGad/ps-legion-marketplace/issues/232)) ([191174e](https://github.com/BlackGad/ps-legion-marketplace/commit/191174e7752d4efd1fe7b0e73fe858490041880f))
* **strategy:** record the milestone stage on the milestone ([#233](https://github.com/BlackGad/ps-legion-marketplace/issues/233)) ([218bb6f](https://github.com/BlackGad/ps-legion-marketplace/commit/218bb6f7a2c52e75e12d343d50dd6424b0480c3b))


### Documentation

* add a contribution policy with a sign-off check ([#230](https://github.com/BlackGad/ps-legion-marketplace/issues/230)) ([e328afb](https://github.com/BlackGad/ps-legion-marketplace/commit/e328afb3e40128429e8feb6cd3a4fe700d564681))
* document legion run for an account's tool ([#236](https://github.com/BlackGad/ps-legion-marketplace/issues/236)) ([c3313b5](https://github.com/BlackGad/ps-legion-marketplace/commit/c3313b5d0f71425093fa73069981191b2a7d8170))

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
