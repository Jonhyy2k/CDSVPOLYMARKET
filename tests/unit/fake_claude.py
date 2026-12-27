"""A stand-in for Anthropic's servers. The real package is used, so requests are the ones that would be sent."""
import json

import anthropic
import httpx2

KEY = "test-key-that-must-never-be-stored"


class Server:
    """Gives the prepared answers in order. An answer is a dict (sent as JSON), a text, or (status, message) for a refusal by the server."""

    def __init__(self, *answers, tokens=(1000, 200), stop="end_turn"):
        self.answers, self.tokens, self.stop, self.asked = list(answers), tokens, stop, []

    def __call__(self, request):
        body = json.loads(request.content)
        self.asked.append(body)
        answer = self.answers.pop(0) if self.answers else (500, "no answer prepared")
        answer = answer(body) if callable(answer) else answer
        if isinstance(answer, tuple):
            status, message = answer
            return httpx2.Response(status, json={"type": "error", "error": {"type": "error", "message": message}})
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return httpx2.Response(200, json={
            "id": "msg", "type": "message", "role": "assistant", "model": body["model"], "stop_reason": self.stop, "stop_sequence": None,
            "content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": text}],
            "usage": {"input_tokens": self.tokens[0], "output_tokens": self.tokens[1]}})

    def connect(self, key):
        return anthropic.Anthropic(api_key=key, max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self)))

    @property
    def models(self):
        return [a["model"] for a in self.asked]


TASKS = {"You read the rules": "contract", "You read part of a company's 8-K": "filing", "A prediction market is about one company": "entity", "A prediction market pays": "narrative"}


class Scripted(Server):
    """Answers by task, whatever the order. Each answer is as in Server, and can be used many times."""

    def __init__(self, **by_task):
        super().__init__()
        self.by_task, self.tasks = by_task, []

    def __call__(self, request):
        system = json.loads(request.content)["system"]
        task = next(name for start, name in TASKS.items() if system.startswith(start))
        self.tasks.append(task)
        self.answers = [self.by_task.get(task, (500, "no answer prepared"))]
        return super().__call__(request)
