const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { FuseVersion, FuseV1Options } = require("@electron/fuses");

module.exports = async context => {
  const { electronPlatformName, appOutDir, packager } = context;
  await packager.addElectronFuses(context, {
    version: FuseVersion.V1,
    [FuseV1Options.RunAsNode]: true,
    [FuseV1Options.EnableNodeCliInspectArguments]: true,
    [FuseV1Options.EnableCookieEncryption]: true,
    [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
    [FuseV1Options.OnlyLoadAppFromAsar]: true,
    [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: ["darwin", "win32"].includes(electronPlatformName),
    [FuseV1Options.GrantFileProtocolExtraPrivileges]: false,
  });
  if (electronPlatformName !== "darwin") return;
  const bundle = path.join(appOutDir, packager.appInfo.productFilename + ".app");
  execFileSync("bash", [
    path.join(__dirname, "../scripts/desktop/sign-mac.sh"), bundle,
    process.env.CAREER_NOTARY_PROFILE || "--adhoc",
  ], { stdio: "inherit" });
};
