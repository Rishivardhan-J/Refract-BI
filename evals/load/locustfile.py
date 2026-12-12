"""Locust version of the same scenario:  locust -f locustfile.py --host http://127.0.0.1:8000 -u 20 -r 5
(install with `pip install locust`; it is not an API dependency). Set DATASET_ID to a big uploaded dataset."""
import os
import random

from locust import HttpUser, between, task

from run_load import QUESTIONS


class Analyst(HttpUser):
    wait_time = between(1, 3)

    @task
    def ask(self) -> None:
        r = self.client.post(f"/api/datasets/{os.environ['DATASET_ID']}/ask", json={"question": random.choice(QUESTIONS)})
        if r.ok:
            with self.client.get(f"/api/runs/{r.json()['run_id']}/events", stream=True, name="/runs/[id]/events") as s:
                for line in s.iter_lines():
                    if line and line.startswith(b"event: ") and line[7:].strip() in (b"answer", b"why", b"clarify", b"error"):
                        break
