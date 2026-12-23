.PHONY: run test eval sample

run:
	uv run python auto_blur.py assets/sample.mp4 --overwrite

test:
	uv run pytest -q

eval:
	uv run python -m evals.evaluate

sample:
	uv run python -m evals.make_sample
