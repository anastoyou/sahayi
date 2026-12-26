"""Open the interface with a stand-in AI, for trying it without an API key.

Run: python -m tests.try_interface
The replies are scripted. Settings and chats go to a temporary folder. A message
containing "permission" makes the assistant ask before running a harmless command.
"""

import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def choose_answer(messages):
    last = messages[-1]
    if last["role"] == "tool":
        return {"content": f"**പൂർത്തിയായി!** Finished:\n\n```\n{last['content'][:300]}\n```"}
    if "permission" in str(last["content"]):
        name, arguments = "run_powershell", {"command": "Write-Output hello"}
    else:
        name, arguments = "system_info", {}
    function = {"name": name, "arguments": json.dumps(arguments)}
    call = {"id": f"call_{time.time_ns()}", "type": "function", "function": function}
    return {"content": None, "tool_calls": [call]}


class StandIn(BaseHTTPRequestHandler):
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        model = {"id": "stand-in", "object": "model", "created": 1, "owned_by": "test"}
        self.reply({"object": "list", "data": [model]})

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        messages = json.loads(self.rfile.read(size))["messages"]
        message = {"role": "assistant", **choose_answer(messages)}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        self.reply(
            {"id": "1", "object": "chat.completion", "created": 1, "model": "stand-in",
             "choices": [choice]}
        )

    def log_message(self, *_):
        pass


def main():
    ai = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ["SAHAYI_DATA_DIR"] = folder
        from sahayi.core.config import Settings
        from sahayi.server import LocalServer, Service

        Settings(
            provider="custom",
            model="stand-in",
            base_url=f"http://127.0.0.1:{ai.server_port}/v1/",
            speak_replies=False,
            permission_mode="ask_sensitive",
        ).save()
        server = LocalServer(Service())
        server.start()
        print(server.url, flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            server.close()


if __name__ == "__main__":
    main()