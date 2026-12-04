# Proofreader beta release

The current beta is `0.1.0-beta.1`. The app shows that version in Settings. The Python package uses the equivalent `0.1.0b1` and the operating-system bundle version is `0.1.0`.

Before tagging, run the **Release** workflow on the reviewed commit with **Create an unpublished rehearsal draft** checked. It builds both installers, runs the install checks and creates a draft whose tag name includes the workflow run ID. Keep this draft unpublished. Running the workflow with that setting off checks the installers without creating a draft.

For an approved candidate, run **Release** from its matching `v*` tag. It attaches the tested Windows MSI and its checksum to a prerelease draft. Both architectures are tested in the universal Mac build. Download the **proofreader-macos-signing** artifact from the same run. On the maintainer's unlocked Mac, check its SHA-256 file, use Briefcase 0.4.7 and run `scripts/sign_ci_app.sh proofreader-macos-app.tgz` from a checkout of the exact tagged commit. This uses the same local Developer ID and notarization workflow as HeOCR Desktop. Attach the signed, notarized DMG and regenerate `SHA256SUMS.txt` over the two final installers before publishing. The ad-hoc DMG in the rehearsal is for testing.

The beta can build the HeOCR wheel from the full commit in `tesseract/pins.json`. The local wheel version includes the commit prefix and both the checkout and packaged app require that version. Tagged builds outside the beta still require a published wheel. The installer verifies the public n2 model and its bundled notice, licence and credits against the existing pins.

The Windows installer installs for the current user. The release test uses a fresh standard account with a Hebrew name, opens an invented PDF from a path with Hebrew and spaces, times both local readers on three pages, types a correction, saves Word and checks uninstall preserves the exported document. The job report identifies the runner OS and RAM. The app and its children have an 8 GiB memory limit. The GitHub-hosted Windows runner is a Server image, so this does not replace testing on a Windows 10 or 11 PC. The silent install test reports the MSI signature and does not display SmartScreen.

A maintainer publishes the approved draft and updates the download page. The app has no background update check or crash reporting. The app data folder keeps the local books, settings, per-page edit history and queued donations. A crash does not send any of these. Donation and optional cloud readers follow their normal consent and settings.
