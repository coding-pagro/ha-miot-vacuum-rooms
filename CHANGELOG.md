# Changelog

## [0.5.0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/compare/v0.4.0...v0.5.0) (2026-12-29)


### Features

* Fehlercodes, Meldungen und Ergebnis des letzten Laufs anzeigen ([1e5cae8](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/1e5cae8e652210b10e8b959034dd8be9cf261a44)), refs [#56](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/56)
* Fehlercodes, Robotermeldungen und Ergebnis des letzten Laufs ([64a8849](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/64a8849d2c65204a9d39aff41221e5b9d3edc202))


### Bug Fixes

* Wartezeit des Ergebnis-Sensors beim Beenden abbrechen ([153c4e7](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/153c4e70524b519f7bd00eb4456f6a6afa04eca2))

## [0.4.0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/compare/v0.3.0...v0.4.0) (2026-12-09)


### Features

* Frischwassertank beim Stationsfehler 4502 anzeigen ([fa2ed2f](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/fa2ed2f597fcfd8f6bc9d4371a0190a7f12a5c02))
* Frischwassertank beim Stationsfehler 4502 anzeigen ([09bad78](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/09bad78800f536d445a3b1cef651a20a404af35a))


### Bug Fixes

* "pausiert" in der Station erst nach 2 s stabilem Zustand anzeigen ([067bd35](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/067bd35a0a5e6d488901bed2246aad0985a09c5b))
* Mopp-Waschen mitten im Auftrag nicht mehr als pausiert anzeigen ([7987a1c](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/7987a1c2f3974a6dc495c5dbe835ec521df9f11c))
* Mopp-Waschen mitten im Auftrag nicht mehr als pausiert anzeigen ([6d69ad5](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/6d69ad522c4cfd56a5f6982a8205d66377c25c03))
* Review-Befunde zur Pause-Anzeige einarbeiten ([c567450](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/c5674505693dd6eeed4da508363e9e0ed370cd23))
* Review-Kleinigkeiten zu Tanksensoren und 4502 einarbeiten ([1a475c3](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/1a475c3c6fd3d2634e619beea8060d61d56dbe47))

## [0.3.0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/compare/v0.2.0...v0.3.0) (2026-12-03)


### Features

* controller overrides and water level sync ([2e8801e](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/2e8801e7be4874afb9450e13531468018a7319b6))
* optional settings for a single run in clean_rooms and clean_floor ([4c6b8c0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/4c6b8c06f3e980460e8f0fc520cb033f8dddfa29))
* run settings for clean_rooms and clean_floor ([6bb0487](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/6bb0487579d082dd9a6d768e28a073d7f02530d6))


### Bug Fixes

* address review findings ([313a609](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/313a609d60821d488881389a15892a3bf5fbaff0))
* re-check readiness between override options ([fe22002](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/fe22002177fd507ff81a4f8ad5f7d29acd5f1937))
* refuse run settings whose command cannot be sent ([c2e2ea1](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/c2e2ea188da5e0e03ad08e13509a33ee365ee364))

## [0.2.0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/compare/v0.1.0...v0.2.0) (2026-11-28)


### Features

* **controller:** queue starts and wait for readiness ([b7b731c](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/b7b731c5cf2b76038adf82d16983704f8d2b3a1a))
* **services:** add wait field to clean_rooms and clean_floor ([bc92f48](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/bc92f4832b413dfe3532c866b5b54b3573e82a89))


### Bug Fixes

* **button:** remove orphaned room buttons when rooms change ([5d8ad92](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/5d8ad927672a4a73f61b39f849f6cf22a5b99533))
* consume cancelled start task exceptions and filter known roles ([131d82e](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/131d82ecc5daa7471788e994ff11dfdc002e9812))
* **controller:** address follow-up review findings ([36e53cb](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/36e53cb60f99b4399901b55a83fd8d9a658539e0))
* **controller:** guard concurrent starts, empty room lists, and partial errors ([b30350b](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/b30350bff83eae06322e9b57a02ff055dfc0f61a))
* **controller:** run starts in their own task and cancel them on stop ([2f87d67](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/2f87d679d2452cfd9ef7f75c19a35755a828ed8d))
* **discovery:** drop unused prop_water_tank required role ([b991b63](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/b991b63d268122af1ebd6c65586f045e79dca917))
* **options:** reject duplicate room IDs and translate room list errors ([654bd35](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/654bd35caa677d0d8bc38ad4f2807148c186d5cc))
* resolve code review findings ([26429d3](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/26429d3d35164be63ec80c995f98a224ba465335))
* Review-Befunde ([0095c51](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/0095c51eb7d84d3a3849f520247963bf18f5bd2e))
* **select:** mark select entities unavailable when source is unavailable ([9348a6c](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/9348a6cdea2974c9a6d7b40d1fec9c6373d7392a))
* **source_health:** reload entry when source entities are renamed ([96aad07](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/96aad075fd02885ef9040b382fdd166826baa871))

## [0.1.0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/compare/v0.1.0...v0.1.0) (2026-11-08)


### Features

* add "Rooms in current run" sensor ([213445f](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/213445f7ae6340707e547f4a7b6c49cfcf4258d3))
* add switch "Use room settings from the app" ([fb107d7](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/fb107d7f1118dcd5229911eb6e7265d7425f67c0)), closes [#4](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/4)
* add vacuum entity with safe start, fan speed and area cleaning ([56a6d3a](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/56a6d3a216920a2090c81a15744b5677cb821e15)), closes [#3](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/3)
* check sources again on entity registry changes ([24e46cf](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/24e46cf9e1fa3565aa0192632eb45c292ee98ad1))
* **check:** update the WSL venv when requirements_test.txt changes ([18f66fc](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/18f66fcb03ed0e631361aab34cdc1e49657874e7))
* config entry diagnostics with redacted device ID ([6e86e9a](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/6e86e9a0ad497c91643c8fea2c3954d80af9824a))
* **controller:** verify start with retry for clean_rooms and clean_floor ([55c4f1b](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/55c4f1b8556fe5978b69cdeb631c3caced6aa95f))
* heal sources and show repair issues on load ([44ba68a](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/44ba68ab57a5f9111de4fdbcd38fe0cbc28d4201))
* initial MIoT vacuum rooms integration ([acd3873](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/acd3873f3710b86877dc6dbe09939ca6f81e2b1e))
* Raum im Konfigurationsdialog anlernen ([98b148f](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/98b148f12f8e97a517e5e9b09b6e08795cb5def0)), closes [#7](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/7)
* remember the Xiaomi device and clear issues on unload ([59f8ed9](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/59f8ed9140fc8f911dda8eb8bb1445b6b3190cc5)), closes [#31](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/31)
* Show robot and station problems (error codes) as text ([8c934bb](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/8c934bbfe23fe05516b49049b32f6ef7a9a69a5f)), closes [#10](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/10)
* Start-Verifikation mit Retry für clean_rooms und clean_floor ([6975b25](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/6975b25a543121dc343d78ace0fadef8102e368d))
* Stopp beendet offenen Auftrag in der Station ([8c9ffae](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/8c9ffaeda6fcfeceae6e0851981956afb2cfcd80)), closes [#27](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/27)
* translate raw clean values into a room display ([72365fa](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/72365faf0cd78f091786f1fdd755db3b3dd9e2d1))
* **vacuum:** hide fan speed in Customised mode, report cleaning mode ([57ed465](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/57ed465c3f4661bdb4cdaf26288324eb1a3a6c2b))
* **vacuum:** show Cleaning at the dock while a job runs ([194d2e0](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/194d2e01eaeea0c5ab5ab1ad5b7b8fba3c999981))


### Bug Fixes

* apply review notes ([e07bb7c](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/e07bb7c61362bc4c71a639b6b2033c9191c0f049)), closes [#5](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/5)
* check the job status before room starts ([d96d01f](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/d96d01f060c33e8abba92aa231bd0d9aeeceeac3))
* review findings ([23625da](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/23625da892fc4c217bb88a0f6535fde085201b53))
* Review-Befunde ([734195c](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/734195c6030a59b94b055551c0924e89bab5653d))
* Review-Befunde ([8d3b2c7](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/8d3b2c7ea06f5b6f2fc0a27d22208cadf6414411)), closes [#7](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/7)
* Review-Befunde ([541af51](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/541af516301b946690787ede87724f99d9e4be7d))
* Review-Hinweise (OverflowError, README, Tests) ([ddd91b6](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/ddd91b60e71b7a3818e2bb01d2f58996c3c3e5bb)), closes [#10](https://github.com/coding-pagro/ha-miot-vacuum-rooms/issues/10)
* **vacuum:** translate the fan speed label, treat job status None as idle ([a97e127](https://github.com/coding-pagro/ha-miot-vacuum-rooms/commit/a97e127f0e29d4144a08ddda98e5c82c951431a5))
