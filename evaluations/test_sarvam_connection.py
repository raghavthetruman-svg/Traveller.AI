
"""
Traveller.AI - Sarvam API Connection Test
Tests a live connection without printing the API key.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sarvamai import SarvamAI

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"

load_dotenv(ENV_FILE)


def test_sarvam_connection():
    api_key = os.getenv("SARVAM_API_KEY")

    if not api_key:
        print("FAILED: SARVAM_API_KEY was not found in .env")
        return False

    try:
        print("API key found.")
        print("Initialising Sarvam client...")

        client = SarvamAI(
            api_subscription_key=api_key
        )

        print("Sending request to Sarvam AI...")

        response = client.chat.completions_v2(
            model="sarvam-105b",
            messages=[
                {
                    "role": "user",
                    "content": (
                        "What is the capital of Switzerland? "
                        "Answer in one short sentence."
                    )
                }
            ],
            temperature=0.2,
            max_tokens=500,
            reasoning_effort=None,
        )

        choice = response.choices[0]
        message = choice.message
        answer = message.content

        print("\n" + "=" * 50)
        print("SARVAM API RESPONSE")
        print("=" * 50)
        print(f"Model: {response.model}")
        print(f"Finish reason: {choice.finish_reason}")
        print(f"Visible answer: {answer!r}")

        if not answer:
            reasoning = getattr(message, "reasoning_content", None)
            print(f"Reasoning content available: {bool(reasoning)}")
            print("\nThe API responded, but no visible answer was returned.")
            return False

        print("\n" + "=" * 50)
        print("CONNECTION TEST SUCCESSFUL")
        print("=" * 50)
        print(f"Answer: {answer}")
        print("=" * 50)

        return True

    except Exception as error:
        print("\nSARVAM API REQUEST FAILED")
        print(f"Error type: {type(error).__name__}")
        print(f"Error details: {error}")
        print("Please do not share your API key.")
        return False


if __name__ == "__main__":
    success = test_sarvam_connection()
    sys.exit(0 if success else 1)
