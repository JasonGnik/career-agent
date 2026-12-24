module.exports = ({ packager }) => {
  if (!require('./package.json').googleOAuth.clientId) return

  const clientSecret = process.env.GOOGLE_DESKTOP_CLIENT_SECRET?.trim()
  if (clientSecret) {
    packager.config.extraMetadata = { ...packager.config.extraMetadata, googleOAuth: { clientSecret } }
  } else if (process.env.GITHUB_REF_TYPE === 'tag') {
    throw new Error('Set GOOGLE_DESKTOP_CLIENT_SECRET to package Google sign-in for a release.')
  }
}
