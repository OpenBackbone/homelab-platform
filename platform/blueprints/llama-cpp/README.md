# llama.cpp server

> **Deployment:** Compose project, deploy through the instance's
> `deploy-workloads` pipeline.

OpenAI-compatible `llama-server` (CUDA) on a GPU host
(`<gpu-lan-ip>:11434`), on demand.

Models live in `/data/llama-cpp`; `.env` selects the active one and the
context size (see `.env.example`). Set `LLAMA_MODEL` to the GGUF filename in
`/data/llama-cpp` and `LLAMA_CTX_SIZE` to the context window to use.

## Deploy

`platform/apply/apply.py` runs on the workload host; `hooks/pre-deploy.sh`
checks that the selected model exists, then Compose starts and the deploy waits
for `/health`. The service is on demand: stop it when the GPU is needed
elsewhere.

## Verify

```sh
curl -fsS http://<gpu-lan-ip>:11434/health
curl -fsS http://<gpu-lan-ip>:11434/v1/models
```
