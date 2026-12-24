{ lib, python3Packages, makeWrapper, stdenv, openssh, git, iw, iproute2, iputils }:

python3Packages.buildPythonApplication {
  pname = "home-noc";
  version = lib.head (builtins.match ".*__version__ = \"([^\"]+)\".*" (builtins.readFile ../homenoc/__init__.py));
  pyproject = true;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [ ../homenoc ../tests ../examples ../pyproject.toml ../README.md ../LICENSE ];
  };

  build-system = [ python3Packages.setuptools ];
  nativeCheckInputs = [ python3Packages.pytestCheckHook git ];
  __darwinAllowLocalNetworking = true;      # the tests talk to pretend devices on 127.0.0.1

  makeWrapperArgs = [
    "--suffix" "PATH" ":" "${lib.makeBinPath ([ openssh git ] ++ lib.optionals stdenv.hostPlatform.isLinux [ iw iproute2 iputils ])}"
  ];

  meta = {
    description = "Watch, map and back up a home network from one inventory file";
    homepage = "https://github.com/polynomial/home-noc";
    license = lib.licenses.mit;
    mainProgram = "noc";
  };
}
