{
  description = "Watch, map and back up a home network from one inventory file";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" ];
      each = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = each (pkgs: rec {
        home-noc = pkgs.callPackage ./nixos/package.nix { };
        default = home-noc;
      });

      nixosModules.default = import ./nixos/module.nix self;

      checks = nixpkgs.lib.genAttrs systems (system: {
        package = self.packages.${system}.default;
      } // nixpkgs.lib.optionalAttrs (nixpkgs.lib.hasSuffix "linux" system) {
        monitor = nixpkgs.legacyPackages.${system}.testers.runNixOSTest (import ./nixos/test.nix self);
      });

      apps = each (pkgs: rec {
        noc = {
          type = "app";
          program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.default}/bin/noc";
          meta.description = "See, check and back up a home network";
        };
        demo = {
          type = "app";
          program = "${pkgs.writeShellScript "noc-demo" ''exec ${noc.program} demo "$@"''}";
          meta.description = "Every web page on this computer, with a made-up house behind it";
        };
        default = noc;
      });

      devShells = each (pkgs: {
        default = pkgs.mkShell {
          packages = [ (pkgs.python3.withPackages (p: [ p.pytest ])) pkgs.ruff pkgs.gitleaks pkgs.git ];
        };
      });
    };
}
