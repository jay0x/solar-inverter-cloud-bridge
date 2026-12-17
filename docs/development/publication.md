# GitHub and HACS publication

## Identity and current status

- Product: **Solar Inverter Cloud Bridge**.
- Maintainer: **jay0x**; repository: [jay0x/solar-inverter-cloud-bridge](https://github.com/jay0x/solar-inverter-cloud-bridge).
- Integration domain and component directory: `solar_inverter_bridge`.
- Release: **1.3.3**, panel **0.31.1**, ledger schema **5**, incident schema **1**.
- Tested minimum Home Assistant version: **2026.10.4**; tested HACS version: **2.0.5**.

The public repository is included in the default HACS catalog. Version 1.3.3 is
a normal release, not a pre-release. Current
checks and installation evidence are in [verification](../verification/README.md).
Home Assistant Marketplace uses the same `hacs/default` catalog and `hacs.json`;
there is no separate catalog submission. Catalog inclusion was approved and merged
in [hacs/default #13972](https://github.com/hacs/default/pull/13972) on November 19, 2026.
Installation documentation leads with store search; custom-repository instructions
are a fallback while a local catalog is refreshing.

A commit pushed to `main` does not publish a release. Keep the published release and source versions distinct;
create a new tag and GitHub Release only when release publication is explicitly requested.

## Repository contents and installation

HACS installs the single integration under `custom_components/solar_inverter_bridge`.
All runtime assets, translations and brand images are inside that directory.
Updating over an older HACS download can leave a stale precompressed frontend asset
beside the new source. Verify gzip-negotiated responses before concluding that the
browser is showing the installed panel.
`hacs.json` supplies the product name and minimum HA version. No `zip_release` mode
is configured: the manual-install ZIP layout is not a HACS ZIP layout.

Public source includes the component, tests, tools, public documentation, license
notices and GitHub metadata. Exclude private access/evidence files, databases,
caches and generated outputs. Review both tracked and intended untracked files.

## Required documentation review before publication

Recheck documentation against the **exact source fingerprint to be released**.
Describe current behavior and qualification without internal development chronology.

| Area | Compare against |
| --- | --- |
| Product name, version, HA minimum and URLs | `manifest.json`, `hacs.json`, panel version and actual repository |
| Installation and updates | Config flow, component layout, saved data and preserved IDs |
| Collector routing and protocols | Listener/admission code and required network configuration |
| Profile/readings/control counts | `core/profile_catalog.py`, `catalogue.py` and `drivers.fields_for()` |
| Controls and failure behavior | Executor, readback/reconciliation, native entities and administrator checks |
| Hardware claims and gaps | Synthetic, installation and physical-device evidence |
| License/provenance | MPL license, inherited MIT notice and pinned source references |
| Links and examples | Public checkout, documentation/issue URLs and installation instructions |

Read inventories and validate documentation without packaging or hardware access:

```bash
python -c 'from custom_components.solar_inverter_bridge.core.profile_catalog import catalogue_view; print([(p["profile_id"], p["measurements"], p["controls"]) for p in catalogue_view()])'
python tools/check_docs.py
git diff --check
```

The checker validates links, language placement and license digests. Semantic
agreement with the code and the scope of hardware claims still require review.

## Release checks

**No release until the required tests pass for the exact candidate.** A passing
branch run does not cover the separate tag run. Missing, pending, skipped,
canceled or failed required checks block publication. If a test cannot run in
one environment, run it in a suitable environment and record the result.
Investigate intermittent failures, fix the cause and cover the failure with a
regression test. Do not retry until green, weaken assertions or disable checks.

1. Finish the documentation review and applicable suites in [testing](testing.md).
   Verify source hashes, retained IDs/preferences and UI behavior on an authorized
   test installation, with a fresh snapshot before changes.
2. Push the reviewed commit to `main`. Require successful push runs of **Test
   candidate** (offline, HA, docs, panel and router tests) and **Validate
   integration metadata** (HACS and Hassfest). Verify the ref, commit SHA, job
   and step results. Check documentation and issue URLs, description and topics.
3. Verify HACS installation of the intended candidate. Source deployment alone is
   not proof that HACS can install it.
4. Push a new `v<manifest version>` tag at that exact SHA **before** creating the
   GitHub Release. Wait for both workflows triggered by the tag push and verify
   their results separately. Never let release creation implicitly create the tag.
5. Recheck that `main` and the tag still point to the tested SHA. Publish from
   the existing tag with supported features and limitations. Verify the published
   release, tag and checks. Record the SHA and both sets of run IDs. Do not move
   a published tag. A manual ZIP is optional and requires explicit build
   authorization and verification; workflows do not automatically publish one.
6. This repository is already listed in the default HACS catalog; subsequent releases
   do not require another inclusion pull request.

## Official references

- [General HACS requirements](https://www.hacs.xyz/docs/publish/start/)
- [Integration requirements](https://www.hacs.xyz/docs/publish/integration/)
- [HACS action](https://www.hacs.xyz/docs/publish/action/)
- [Default repository inclusion](https://www.hacs.xyz/docs/publish/include/)
- [HA integration manifest](https://developers.home-assistant.io/docs/creating_integration_manifest)
