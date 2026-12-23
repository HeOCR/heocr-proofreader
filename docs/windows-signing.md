# Signing the Windows app

The certificate is Certum's Open Source Code Signing certificate. Its key stays in Certum's SimplySign cloud. It answers only while the maintainer is logged in to SimplySign Desktop, with a one-time code from their phone. No password, code or key is stored in GitHub, in this repository or in our scripts.

GitHub Actions builds everything. The maintainer's Mac only signs:

1. The Release run builds the app and offers `HeOCR Proofreader.exe`.
2. The Mac signs it and sends back only the signature. The run attaches the signature to its own file and packs the `.msi`.
3. The Mac signs the `.msi` the same way.
4. The run accepts each file only if the signature is valid, has a timestamp and carries the expected name, and both files have the same certificate.

Signatures are SHA-256 with an RFC 3161 timestamp from Certum, so they stay valid after the certificate expires.

## Once

1. On the Mac: `brew install jsign osslsigncode` and `brew install --cask simplysign`.
2. Check the login, before any build: `python3 scripts/sign_windows.py --check --signer "NAME"`, with the name (CN) on the certificate, letter for letter. It asks for the login ("Connect with cloud" in SimplySign Desktop's menu), waits until you say you are logged in, and signs only a small test file. It also shows whether Java can load Certum's library and whether the certificate's issuer is the one we expect.
3. Set the repository variable `WINDOWS_SIGNER` to that name. It is not a secret. Until it is set, builds are unsigned, as before. Once it is set, a build is signed by that name or fails.

## Each release

1. Push the version tag, which starts the Release workflow. To try signing without a tag, start the workflow with `sign`.
2. Run `python3 scripts/sign_windows.py RUN_ID`. It accepts only a Release run of a commit on `main`, and shows that commit and the signer's name.
3. When the app is ready, the script asks for the login. Only then does the maintainer log in, with the code from their phone, and then tells the script: Enter in its terminal, or the `touch` command it prints. It does not look for the login before that, because each look opens SimplySign's window. Both signatures are made in that one session.
4. When the script says so, choose "Disconnect from cloud" in SimplySign Desktop's menu. While it is logged in, any program of that user on the Mac could sign.
5. Leave the script running until it says how the run ended. It then deletes the branch that carried the signatures.

If a signature doesn't arrive in 90 minutes, the run fails and nothing is released. Run it again.

## Rehearsal

`--rehearse-library`, `--rehearse-signer` and `--rehearse-pin` sign with a throwaway key in SoftHSM instead of Certum's. The run must be on a test branch that trusts the throwaway certificate and names it in `WINDOWS_SIGNER`. Never merge that branch.

## Renewal and trouble

- The certificate lasts a year. A renewed one has a new thumbprint.
- If the name on the certificate changes, change `WINDOWS_SIGNER`. If its issuer changes, add the new issuer's certificate next to `scripts/certum-code-signing-2021-ca.pem`.
- If someone else may have signed with the key: revoke the certificate in the Certum account at once. Certum also requires an answer within 24 hours when it reports misuse.
