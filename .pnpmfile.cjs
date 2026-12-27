// marimo's packages name each other as `workspace:` dependencies, which exist in
// marimo's repository alone. `packages/outputs` depends on those its renderer uses.
const readPackage = (manifest) => {
  if (manifest.name?.startsWith("@marimo-team/")) {
    for (const [name, version] of Object.entries(manifest.dependencies ?? {})) {
      if (version.startsWith("workspace:")) {
        delete manifest.dependencies[name];
      }
    }
  }
  return manifest;
};

module.exports = { hooks: { readPackage } };
