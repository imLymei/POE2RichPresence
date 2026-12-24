{
  description = "Discord Rich Presence for Path of Exile 2";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      forAllSystems = nixpkgs.lib.genAttrs [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      # Everything the dev shell, the package and the autostart modules share,
      # per system. On Linux the interpreter also carries the tray's GUI
      # bindings (PyGObject cannot live in a uv venv there); elsewhere the
      # package is the headless presence loop only.
      mkSystem =
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          linux = pkgs.stdenv.hostPlatform.isLinux;
          # The Gtk typelib chain declares dependencies on GI namespaces that
          # nixpkgs ships no typelib for (xlib, cairo). Nothing imports them, so
          # compiled empty stubs satisfy gobject-introspection's dependency
          # resolution. Filenames must match the namespace case verbatim.
          typelibStubs = pkgs.stdenv.mkDerivation {
            pname = "gi-typelib-stubs";
            version = "1";
            nativeBuildInputs = [ pkgs.gobject-introspection ];
            buildCommand = ''
              mkdir -p $out/lib/girepository-1.0
              for spec in ${
                nixpkgs.lib.concatStringsSep " " [
                  "xlib:2.0"
                  "cairo:1.0"
                  "HarfBuzz:0.0"
                ]
              }; do
                ns=''${spec%%:*}; ver=''${spec##*:}
                cat > "$ns.gir" <<EOF
              <?xml version="1.0"?>
              <repository version="1.2" shared-library="libc.so.6"
                          xmlns="http://www.gtk.org/introspection/core/1.0">
                <namespace name="$ns" version="$ver">
                  <enumeration name="xstub">
                    <member name="xstub0" value="0" c:identifier="xstub0"/>
                  </enumeration>
                </namespace>
              </repository>
              EOF
                g-ir-compiler "$ns.gir" -o "$out/lib/girepository-1.0/$ns-$ver.typelib"
              done
            '';
          };
          typelibs = nixpkgs.lib.concatMapStringsSep ":" (p: "${pkgs.lib.getLib p}/lib/girepository-1.0") [
            typelibStubs
            pkgs.gtk3
            pkgs.atk
            pkgs.pango
            pkgs."gdk-pixbuf"
            pkgs.gobject-introspection
          ];
          python = pkgs.python3.withPackages (
            p:
            with p;
            [
              psutil
            ]
            ++ nixpkgs.lib.optionals linux [
              pygobject3
              pillow
            ]
          );
          # The source tree as it stands in the working copy (untracked files
          # included, VCS and venv dirs excluded), so the packaged CLI keeps
          # working before the first commit.
          cleanSrc = nixpkgs.lib.cleanSourceWith {
            src = ./.;
            filter =
              path: _type:
              !nixpkgs.lib.elem (baseNameOf path) [
                ".git"
                ".venv"
                "__pycache__"
                "result"
              ];
          };
          srcPkg = pkgs.stdenv.mkDerivation {
            pname = "poe2richpresence-src";
            version = "0.1.0";
            src = cleanSrc;
            installPhase = ''
              mkdir -p $out
              cp -r src/poe2richpresence $out/
            '';
          };
          script = ''
            export PYTHONPATH="${srcPkg}''${PYTHONPATH:+:$PYTHONPATH}"
          ''
          + nixpkgs.lib.optionalString linux ''
            export GI_TYPELIB_PATH="${typelibs}''${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
          ''
          + ''
            exec ${python}/bin/python3 -m poe2richpresence "$@"
          '';
          package = pkgs.writeShellScriptBin "poe2richpresence" script;
        in
        {
          inherit
            pkgs
            linux
            python
            typelibs
            package
            ;
        };
    in
    {
      packages = forAllSystems (system: {
        default = (mkSystem system).package;
      });

      devShells = forAllSystems (
        system:
        let
          m = mkSystem system;
        in
        {
          default = m.pkgs.mkShell {
            packages = [
              m.pkgs.uv
              m.python
            ]
            ++ nixpkgs.lib.optionals m.linux [ m.pkgs.gtk3 ];
            shellHook = ''
              export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
            ''
            + nixpkgs.lib.optionalString m.linux ''
              export GI_TYPELIB_PATH="${m.typelibs}''${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
            '';
          };
        }
      );

      # NixOS: services.poe2richpresence.enable runs the tray in the user's
      # systemd instance at login; set `user` to also enable lingering so it
      # starts at boot, before any login. The CLI lands in systemPackages for
      # manual/headless use (`poe2richpresence`, `poe2richpresence --tray`).
      nixosModules.default =
        {
          config,
          lib,
          pkgs,
          ...
        }:
        let
          cfg = config.services.poe2richpresence;
        in
        {
          options.services.poe2richpresence = {
            enable = lib.mkEnableOption "the Path of Exile 2 Discord Rich Presence tray";
            package = lib.mkOption {
              type = lib.types.package;
              default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
              defaultText = lib.literalExpression "self.packages.<system>.default";
              description = "The poe2richpresence package to run.";
            };
            tray = lib.mkOption {
              type = lib.types.bool;
              default = true;
              description = ''
                Start with the tray icon. When false the service runs the
                headless presence loop instead.
              '';
            };
            user = lib.mkOption {
              type = lib.types.str;
              default = "";
              example = "lymei";
              description = ''
                User whose systemd --user instance runs the service. When set,
                lingering is enabled for that user so the service also starts
                at boot, before any login.
              '';
            };
          };
          config = lib.mkIf cfg.enable {
            environment.systemPackages = [ cfg.package ];
            users.users = lib.mkIf (cfg.user != "") {
              ${cfg.user}.linger = true;
            };
            systemd.user.services.poe2richpresence = {
              description = "Path of Exile 2 Discord Rich Presence";
              wantedBy = [ "default.target" ];
              serviceConfig = {
                ExecStart = "${cfg.package}/bin/poe2richpresence" + lib.optionalString cfg.tray " --tray";
                Restart = "on-failure";
                RestartSec = 5;
              };
            };
          };
        };

      # home-manager: same service in the user's own systemd instance, plus the
      # CLI in home.packages.
      homeManagerModules.default =
        {
          config,
          lib,
          pkgs,
          ...
        }:
        let
          cfg = config.services.poe2richpresence;
        in
        {
          options.services.poe2richpresence = {
            enable = lib.mkEnableOption "the Path of Exile 2 Discord Rich Presence tray";
            package = lib.mkOption {
              type = lib.types.package;
              default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
              defaultText = lib.literalExpression "self.packages.<system>.default";
              description = "The poe2richpresence package to run.";
            };
            tray = lib.mkOption {
              type = lib.types.bool;
              default = true;
              description = ''
                Start with the tray icon. When false the service runs the
                headless presence loop instead.
              '';
            };
          };
          config = lib.mkIf cfg.enable {
            home.packages = [ cfg.package ];
            systemd.user.services.poe2richpresence = {
              description = "Path of Exile 2 Discord Rich Presence";
              wantedBy = [ "default.target" ];
              serviceConfig = {
                ExecStart = "${cfg.package}/bin/poe2richpresence" + lib.optionalString cfg.tray " --tray";
                Restart = "on-failure";
                RestartSec = 5;
              };
            };
          };
        };
    };
}
