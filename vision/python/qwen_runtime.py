"""Persistent local Arduino LLM Brick session for Qwen on UNO Q."""

import json
import logging
from functools import cached_property
from threading import Lock
from urllib.request import Request, urlopen

from arduino.app_bricks.llm import LargeLanguageModel


LOG = logging.getLogger(__name__)
MODEL = "llamacpp:Qwen3.5-0.8B-Q4_0"
SYSTEM_PROMPT = (
    "You are 141, a concise offline assistant. Give a direct answer in one or two "
    "short sentences. Do not invent current camera or sensor readings. "
    "For a communication request, propose words for the user to confirm before speech."
)


class QwenRuntime:
    def __init__(self):
        self.lock = Lock()
        self._clients = {}

    @cached_property
    def model(self):
        # The Brick uses the local llamacpp-models-runner. One instance lives for
        # the lifetime of the App Lab Python process.
        return LargeLanguageModel(
            model=MODEL,
            system_prompt=SYSTEM_PROMPT,
            max_tokens=64,
            temperature=0.6,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        ).with_memory(4)

    def _client(self, system_prompt=SYSTEM_PROMPT, max_tokens=64, temperature=0.4):
        key = (system_prompt, max_tokens, temperature)
        client = self._clients.get(key)
        if client is None:
            client = LargeLanguageModel(
                model=MODEL,
                system_prompt=system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            )
            self._clients[key] = client
        return client

    def stream(self, prompt, images=None, system_prompt=None):
        with self.lock:
            if system_prompt:
                yield from self._client(system_prompt=system_prompt, max_tokens=64, temperature=0.5).chat_stream(prompt, images=images)
            else:
                yield from self.model.chat_stream(prompt, images=images)

    def complete(self, system_prompt, prompt, max_tokens=64, temperature=0.2):
        with self.lock:
            return self._client(system_prompt=system_prompt, max_tokens=max_tokens, temperature=temperature).chat(prompt)

    @staticmethod
    def count_tokens(text):
        """Count generated tokens with the same on-board llama.cpp tokenizer."""
        if not text:
            return 0
        try:
            body = json.dumps({"model": MODEL.split(":", 1)[1],
                               "content": text, "add_special": False}).encode()
            request = Request("http://llamacpp-models-runner:9999/tokenize", body,
                              {"Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=3) as response:
                return len(json.load(response)["tokens"])
        except (OSError, ValueError, KeyError, TypeError) as error:
            LOG.warning("Local Qwen token count unavailable: %s", error)
            return None
