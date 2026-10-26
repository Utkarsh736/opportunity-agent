from locust import HttpUser, task, between

class OpportunityApiUser(HttpUser):
    wait_time = between(0.5, 2)
    @task(3)
    def health(self):
        self.client.get("/health")
    @task(1)
    def list_opportunities(self):
        self.client.get("/opportunities?limit=50")
