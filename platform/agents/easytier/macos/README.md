# Native macOS EasyTier node

Native macOS networking for a Mac that joins the EasyTier mesh without Docker.
These files are the source of truth for the EasyTier LaunchDaemon and the
non-secret network template.

## Initial installation

Requirements: Apple Silicon macOS, root authorization, SSH access to a host
that already runs the network. The EasyTier GUI must not run a second copy of
this network. Use a trusted, Git-synchronized checkout of this repository.

Download the pinned EasyTier release (`easytier-macos-aarch64-v2.6.4.zip` from
<https://github.com/EasyTier/EasyTier/releases/tag/v2.6.4>) into a private
temporary directory, then verify it **before executing any binary**:

```sh
printf '%s  %s\n' \
  4be1882d1aa36d31c1d6ba0596f2cf8a097e371f8da124212324b2e0f8df7e4b \
  release.zip | shasum -a 256 -c -
unzip release.zip
```

Render `config.example.toml` into a private temporary file (umask 077), replacing
only `CHANGE_ME` with the existing `network_identity.network_secret` read over
SSH from an existing node's `/data/easytier/mesh.toml`. Never print the secret,
put it in command-line arguments, commit it, or regenerate the shared secret.
Pick an unallocated overlay address and make sure no other node uses it.

From this directory:

```sh
sudo bash ./install-root.sh /absolute/path/easytier-macos-aarch64 /absolute/path/private.toml
```

Remove the temporary private config after installation. The scripts make no
backups and refuse to overwrite existing installations. Root authorization is
needed only for EasyTier, its root daemon, and the macOS application firewall
entries.

## Installed files

| Path | Purpose |
| --- | --- |
| `/usr/local/bin/easytier-{core,cli}` | Verified EasyTier 2.6.4 binaries |
| `/usr/local/etc/easytier/mesh.toml` | Root-owned private config, 0600 |
| `/Library/LaunchDaemons/io.homelab.easytier.plist` | Root network daemon at boot |
| `/var/log/easytier.log` | Network startup/error log |

The daemon connects outbound to the configured seed peer, disables incoming
tunnel listeners, automatic hole punching and UPnP, and leaves encryption on.
Management RPC binds to `127.0.0.1:15888`; no LAN subnet, exit route or DNS
override is configured.

## Maintenance

```sh
/usr/local/bin/easytier-cli peer
/usr/local/bin/easytier-cli route
sudo launchctl print system/io.homelab.easytier
sudo launchctl kickstart -k system/io.homelab.easytier
```

For updates, review/commit/push the source files, synchronize through Git,
validate with `plutil -lint` and `easytier-core --check-config`, then explicitly
boot out the relevant job, install its reviewed plist, and bootstrap it again.
Keep the private config/identity and use root ownership for the daemon.
Binary updates must be checksum-verified and compatible with the other nodes;
do not blindly replace 2.6.4 with a `latest` download. Do not log or publish
the full EasyTier config or pairing URLs.
