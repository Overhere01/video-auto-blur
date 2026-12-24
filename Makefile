.PHONY: run page test eval sample demo

run:
	uv run python auto_blur.py assets/sample.mp4 --overwrite

page:
	uv run python page.py

test:
	uv run pytest -q

eval:
	uv run python -m evals.evaluate

sample:
	uv run python -m evals.make_sample

demo:
	uv run python -m evals.make_demo
