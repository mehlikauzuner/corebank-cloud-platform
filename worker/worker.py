import redis
import time

redis_client = redis.Redis(
    host="localhost",
    port=6379,
    decode_responses=True
)


def start_worker():
    print("CoreBank Worker is running...")

    while True:
        task = redis_client.blpop("corebank:tasks", timeout=0)

        if task:
            task_name = task[1]

            print(f"Task received: {task_name}")

            time.sleep(3)

            print(f"Task completed: {task_name}")


if __name__ == "__main__":
    start_worker()