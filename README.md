# t2d-radical

Terminator 2D: NO FATE on [Radical](https://github.com/xob0t/radical), on PC and on the PS Vita.

Radical is the engine: a Unity-compatible runtime that loads a game's shipped Unity data and runs its code. It knows nothing about any one game. This repo holds everything that applies only to T2D:

- the repair rules and the compile gate for T2D's Rewind-recovered IL;
- the platform pass that takes Steamworks out of T2D's code;
- the InControl replacement T2D links against;
- the atlas repack: the page layout and the manifest Radical's texture substitution reads ([docs/atlas-repack.md](docs/atlas-repack.md), `tools/atlas-repack`);
- the input scripts and level coverage runs;
- packaging for the Vita.

You need the game from Steam (build 24040403, Unity 6000.0.60f1). Nothing from the game is in this repo. Every tool here reads your own install, and only after checking that it is a genuine Steam install.

Status: the work is moving here from Radical's repo. See `AGENTS.md`.

MIT licence. Parts come from [t2d-no-fate-vita](../t2d-no-fate-vita) (MIT) and are credited where they appear.
