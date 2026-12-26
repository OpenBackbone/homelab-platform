<p align="center">
  <img src="assets/otti-platform.png" width="128" height="128" alt="otti-platform">
</p>

<h1 align="center">otti-platform</h1>

<p align="center">Let your agents deploy and update your apps on your own machines.</p>

## Why

[Otti](https://github.com/OpenBackbone/otti) gives agents a map of your
machines and keeps them from stepping on each other. otti-platform gives them
a way to ship your apps: describe your machines and apps once, and an agent
turns an idea into a running service, then updates or retires it later.
Because every deploy goes through the same reviewed steps, a fix made today
still works the same next month, whoever (or whichever agent) makes it.

```mermaid
flowchart LR
  You -->|idea| Agent
  Agent -->|"describe and deploy"| Machines["Your machines"]
  Machines -->|report| Otti
```

## What you get

- **One description of your homelab**, kept in git, so every change is
  reviewable and reversible.
- **Safe deploys:** each deploy reserves what it touches in Otti, then checks
  the app is healthy before it finishes.
- **Secrets stay on the machine** that needs them, never in git.
- **Optional extras** when you want them: public access with two-factor login,
  your own git server, and monitoring.

## Get started

1. Use any coding agent that supports skills.
2. Install the Otti skill:

   ```sh
   npx skills add OpenBackbone/otti
   ```

3. Ask your agent: *"Set up otti-platform on my machines by following
   https://github.com/OpenBackbone/otti-platform/blob/main/docs/manual-setup.md,
   then deploy a hello-world app."*

You can also follow the [manual setup guide](docs/manual-setup.md) yourself.

## Learn more

- [Manual setup](docs/manual-setup.md): requirements, first deploy and
  optional stacks.
- [Instance config](config.example/README.md): every config file and field.
- [Deploy runner](platform/apply/README.md) and
  [renderer](platform/render/README.md).
- [otti-dashboard](https://github.com/OpenBackbone/otti-dashboard): see your
  homelab in a browser.

## License

[Apache-2.0](LICENSE).
