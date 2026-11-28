"""Golden-set evaluation of the municipal assistant (local and Phoenix-backed).

Adapted from the course evaluation (context/evaluation/): same dataset, same
deterministic scorers, but each case runs through the real `ChatService`, so
the evaluated prompt, schema enforcement and contract validation are exactly
the ones the chatbot uses.
"""
