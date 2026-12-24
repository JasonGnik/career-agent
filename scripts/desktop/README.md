# Sign the Mac build on your Mac

Use the source revision and ZIP from the same release. Install Xcode and select
its developer tools. Import your Developer ID Application certificate and its
private key into your login keychain.

Save the notary profile once. Run this command and follow the prompts for your
Apple ID, team ID, and app-specific password.

```sh
xcrun notarytool store-credentials career-agent
```

Extract the ZIP to a new folder. Run the script from the repository root. It
signs the extracted app in place. The script uses the first valid Developer ID
Application identity in your keychain. Signing and repackaging preserve the
Google credentials from CI. You need no Google secret on the signing Mac.

```sh
work=$(mktemp -d)
ditto -x -k "/path/to/Career-Agent.zip" "$work"
scripts/desktop/sign-mac.sh "$work/Career Agent.app" career-agent
```

The script signs the Python runtime, native extensions,
Electron helpers, and app with the hardened runtime. The app downloads the
employer browser separately after first launch. The script submits the signed
app to [Apple for notarization](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution),
staples the ticket, and checks Gatekeeper acceptance with `spctl`.

Recreate the DMG, ZIP, block maps, and updater metadata together. Set the
package version to the release version before packaging. This step uses Node
on the release machine. Users only need the app.

```sh
version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$work/Career Agent.app/Contents/Info.plist")
npm --prefix desktop ci
npm --prefix desktop pkg set "version=$version"
npm --prefix desktop run dist -- --mac --arm64 --prepackaged "$work/Career Agent.app"
```

Use the resulting Mac assets in `desktop/dist` together. The unsigned ZIP's
checksum in the original `latest-mac.yml` will fail after signing. Keep the
release in draft until you have tested the signed app on a second Mac.

## Notarize without a local notary profile

Sign on the Mac, attach the signed ZIP to the draft release, and let CI submit
it with the repository secrets below. Then staple on the Mac.

```sh
scripts/desktop/sign-mac.sh "$work/Career Agent.app" --sign-only
ditto -c -k --keepParent "$work/Career Agent.app" signed-app.zip
gh release upload v1.2.3 signed-app.zip
gh workflow run notarize.yml -f tag=v1.2.3 -f asset=signed-app.zip
# After the run succeeds:
xcrun stapler staple "$work/Career Agent.app"
```

Build the DMG and ZIP from the stapled app as above. Sign the DMG with
`codesign --timestamp`, notarize and staple it the same way, then recompute its
block map and checksum in `latest-mac.yml`. Delete the temporary assets.

## Optional tag builds with signing

The Desktop builds workflow tests Mac arm64 and Windows x64 on pull requests
that change packaging. You can also run it manually. Push a tag such as
`v1.2.3` to collect the tested installers and updater files in a **draft**
release. Windows builds stay unsigned. The default Mac build uses a local
ad hoc signature so the Apple Silicon runner can launch it.

To enable Developer ID signing for future version tags, add these repository
secrets. The workflow imports the identity into a temporary runner keychain
and uses the same signing script before it creates installers.

| Secret | Value |
| --- | --- |
| `MAC_CERTIFICATE_BASE64` | Base64 of the exported Developer ID Application PKCS#12 identity |
| `MAC_CERTIFICATE_PASSWORD` | Password for the PKCS#12 file |
| `APPLE_ID` | Apple account email |
| `APPLE_TEAM_ID` | Apple developer team ID |
| `APPLE_APP_SPECIFIC_PASSWORD` | App-specific password for notarization |

## Desktop sign-in

Enable email and password in Supabase, disable **Confirm email**, and set the minimum password length to 12. With confirmation off, registration does not prove mailbox ownership. Anyone who controls the mailbox can reset the password, including for an address entered incorrectly at signup. Review that risk for existing accounts before rollout.

In Supabase **Authentication → Email Templates → Reset password**, use the subject `Your Career Agent password reset code` and this HTML body. The desktop app accepts a 6–10 digit code. It needs no redirect URL for password recovery.

```html
<h2>Reset your Career Agent password</h2>
<p>Enter this code in Career Agent and choose a new password of at least 12 characters.</p>
<p><strong>{{ .Token }}</strong></p>
<p>Do not share this code. If you didn't request a password reset, you can ignore this email.</p>
```

Before enabling Google, apply [the profile policies](../../supabase/migrations/202612140001_profiles.sql) and [the identity trigger](../../supabase/migrations/202612210001_single_identity.sql) once in order. The trigger rejects adding another provider to an existing user. Review any existing users with multiple providers separately. The trigger does not change existing links or revoke sessions. Leave manual linking off.

Keep the Google web client, its secret and the Supabase callback URI for older builds. Keep `http://127.0.0.1:*/**` in Supabase redirect URLs. If either Desktop credential is missing, the app uses that route.

To use Career Agent branding in the system browser, configure the same Google project and Supabase project as the web client.

1. In Google Auth Platform, check **Branding** and the test audience. Under **Clients**, create a [Desktop app](https://developers.google.com/identity/protocols/oauth2/native-app) client. The app uses an ephemeral loopback port and requests only OpenID, email and profile. Gmail access stays separate.
2. In Supabase Authentication, open the [Google provider](https://supabase.com/docs/guides/auth/social-sign-in/auth-google). Append the Desktop ID to **Client IDs** after a comma. Keep the web ID first, preserve the web secret and leave **Skip nonce checks** off.
3. Check that `googleOAuth.clientId` in `desktop/package.json` matches the public Desktop client ID. Anyone can extract the Desktop secret from the app. Never supply the web secret to the app. Never commit a secret or the downloaded JSON.
4. Set the Actions repository secret `GOOGLE_DESKTOP_CLIENT_SECRET` to the matching Desktop secret. Rebuild both packages with **Desktop builds**. Test an existing Google account before distribution.

Tag builds fail if the Desktop ID is set and the secret is missing. Pull requests always use the Supabase web flow. Manual runs follow the tag rule on tags. On branches, they use Desktop OAuth when the secret is available.

For a local build, set `GOOGLE_DESKTOP_CLIENT_SECRET` in the environment before you run `npm --prefix desktop run dist`. Keep the value off the command line. Without it, the app uses the Supabase web flow.

[Supabase automatically links matching email addresses](https://supabase.com/docs/guides/auth/identities). With [confirmation off](https://supabase.com/docs/guides/auth/general-configuration), someone else could have registered that password. Career Agent accepts Google only for an account created with Google that has exactly one Google identity. Use the original method or a different address. Google cannot recover a password account.
