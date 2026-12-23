# Contributing

Thanks for helping make PhotoBridge Wifi better.

## Reporting bugs
Open an issue with:
- your Windows version and iPhone model / iOS version
- what you did, what you expected, and what happened
- for cable import problems, the log from **Settings → Open log**

## Suggesting features
Open an issue and describe the problem you want solved, not only the solution.

## Code changes
1. Fork the repository and create a branch.
2. Run from source: `pip install -r requirements.txt` then `python src/app.py`.
3. Keep it simple: the app uses only the Python standard library plus three optional libraries, and plain HTML/CSS/JavaScript with no build step.
4. Test on Windows with a real iPhone if your change touches transfers or cable import.
5. Open a pull request that explains what changed and why.
