# React Bits in Tandem AI

Checked 2026-11-15 against https://reactbits.dev and
https://github.com/DavidHDev/react-bits (README + LICENSE.md).

## License

**MIT + Commons Clause License Condition v1.0**, copyright David Haz.

- Free for personal and commercial use, including in sites and apps you build with it.
- The Commons Clause adds: you may not "sell, sublicense, or redistribute the components
  themselves ... whether alone, in a bundle, or as a ported version."
- Copies must keep the copyright and permission notice.

## What that means for Tandem AI

Tandem AI is a desktop app that gets distributed. Shipping React Bits source files inside it
would be redistributing the components in a bundle, which the Commons Clause forbids.

So Tandem AI does **not** bundle any React Bits source. This folder holds only
`manifest.json`, which is Tandem AI's own metadata (ids, categories, weights, when to use,
usage snippets, dependency names). The component source is downloaded **on demand at run
time**, on the user's machine, straight from the official registry into the generated
project's `src/components/reactbits/`. The generated site is the user's own product, which
the license explicitly allows. The license text is downloaded alongside the components.

Downloads are cached per user under `~/.tandem_ai/cache/reactbits/` (never shipped).

## Registry

- Per component: `https://reactbits.dev/r/<Name>-<JS|TS>-<CSS|TW>.json` (shadcn registry-item
  JSON with `files[].content` and `dependencies`). Tandem AI uses the `TS-TW` variant.
- Index: `https://reactbits.dev/r/registry.json`.
- Equivalent installers (not used by Tandem AI): `npx shadcn@latest add @react-bits/<Name>-TS-TW`,
  `npx jsrepo@latest add https://reactbits.dev/r/<Name>-TS-TW`, or manual copy-paste.
- Variants: JS-CSS, JS-TW, TS-CSS, TS-TW.
