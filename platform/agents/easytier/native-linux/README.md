# Native Linux EasyTier node

Native EasyTier 2.6.4 node for a Linux host without Docker. The node is a root
systemd service; it has no incoming listeners, no UPnP, no P2P and no hole
punching. It connects outbound to the public seed.

| Item | Value |
| --- | --- |
| Config | `/etc/easytier/mesh.toml` (root, `0600`) |
| Service | `easytier.service` (root) |
| Binary | `/usr/local/bin/easytier-{core,cli}` |

## Install

1. Install the runtime dependencies (the release is a Linux aarch64 build; on a
   musl system, `gcompat` and `libstdc++` may be required):

   ```sh
   sudo apk add unzip gcompat libstdc++
   ```

2. Download the pinned release into a private temporary directory and verify
   it before executing anything:

   ```sh
   curl -fL -o release.zip \
     https://github.com/EasyTier/EasyTier/releases/download/v2.6.4/easytier-linux-aarch64-v2.6.4.zip
   printf '%s  %s\n' \
     f533ec25a7ea714e09f645615012200278058525795cc3bb690ff011aec1a70f \
     release.zip | sha256sum -c -
   unzip release.zip
   ```

3. Render the config from `config.example.toml` into a private file, replacing
   only `CHANGE_ME` with the existing `network_identity.network_secret` read
   over SSH from an existing node's `/data/easytier/mesh.toml`. Never print,
   commit or regenerate the shared secret.

4. From this directory, install the binaries, config and unit:

   ```sh
   sudo sh ./install-root.sh /absolute/path/to/release /absolute/path/to/private.toml
   ```

The script verifies the version, checks the config, refuses to overwrite an
existing installation, enables `easytier.service` and starts it. It makes no
backups.

## Verify

```sh
systemctl status easytier --no-pager
/usr/local/bin/easytier-cli peer
/usr/local/bin/easytier-cli route
```

## Rollback

```sh
sudo systemctl disable --now easytier.service
sudo rm -f /etc/systemd/system/easytier.service /etc/easytier/mesh.toml \
  /usr/local/bin/easytier-core /usr/local/bin/easytier-cli
sudo systemctl daemon-reload
```

Withdraw any ingress route pointing at this node before removing the upstream.
