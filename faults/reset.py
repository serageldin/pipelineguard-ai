import config
from pipelines import generate_data


def reset():
    """Return the whole environment to its healthy starting state."""
    generate_data.main()

    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    config.LOG_FILE.write_text("")

    print("Environment reset to healthy state")


if __name__ == "__main__":
    reset()