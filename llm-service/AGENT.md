# FPL assistant

Install the service requirements (including PyJWT) and set `JWT_SECRET` to the
same private HS256 secret as Spring, at least 32 bytes. Set `BACKEND_URL` to
the internal Spring origin, default `http://backend-api:8081`. The endpoint
rejects missing secrets and the sample Spring fallback.

Send a Spring bearer token to `POST /api/v1/agent/chat` with
`{"query":"Which transfers for my squad?"}`. Responses include `answer`,
a per-turn list of tool names and statuses in `trace`, and article `sources`.
Trace history is not persisted. Article queries require the indexed corpus
and embedding model. News questions fetch the public FPL bootstrap. Squad
and optimization commands require Spring and its configured services.

* **Optimize my team** or **Optimize my squad** submits one optimization with
  the default settings. A question about optimizing does not submit a job.
* **job UUID** checks a previously submitted job. Pending responses include
  the command for checking again. Each turn allows six calls and 60 seconds.
* Without a provider, the assistant returns squad details, news, excerpts
  or a starting XI directly.

External generation is disabled by default. To enable it, set
`AGENT_PROVIDER_ENABLED=true`, `LLM_API_PROVIDER=deepseek` or `qwen`,
`LLM_API_MODEL` to a matching tool-capable model and `LLM_API_KEY` to its
secret. This sends questions, retrieved passages and potentially squad
details to that provider and may incur charges. It permits up to three
provider requests per turn with 400 output tokens each. The provider can
request only read tools. Configure per-account quotas at the gateway before
public deployment. Never commit credentials.

Run offline tests with
`python -m unittest discover -s tests -p test_agent_offline.py`.

The UI uses `Prefer: respond-async` on the chat POST. It receives HTTP 202
with a job ID and polls `GET /api/v1/agent/jobs/{jobId}` with the same JWT.
The API runs the task in its own process. Redis stores only the state and
result, never the token. Pending turns expire after 90 seconds if the process
dies. Responses including the tool trace expire after ten minutes. Other users
receive 404. Without the header, clients receive a synchronous response.
