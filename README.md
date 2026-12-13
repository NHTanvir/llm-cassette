# llm-cassette

Records LLM API calls from OpenAI, Anthropic and Gemini and replays them offline in tests.

```python
from llm_cassette import use_cassette

with use_cassette("cassettes/chat.json"):
    ...  # the first run calls the API, later runs read the file
```

API keys are removed before anything is written. The command line tool, the pytest fixture and the full docs come next.
