const { execFileSync } = require("node:child_process");
const path = require("node:path");

module.exports = ({ electronPlatformName, appOutDir, packager }) => {
  if (electronPlatformName !== "darwin") return;
  const bundle = path.join(appOutDir, packager.appInfo.productFilename + ".app");
  execFileSync("bash", [
    path.join(__dirname, "../scripts/desktop/sign-mac.sh"), bundle,
    process.env.CAREER_NOTARY_PROFILE || "--adhoc",
  ], { stdio: "inherit" });
};
