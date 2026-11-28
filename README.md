# Miaomory article site

GitHub Pages serves `docs/` on this branch. The article text and diagrams come from `docs/ARTICLE.md`, `docs/ARTICLE.en.md`, and `docs/assets/` on the product's `main` branch. Edit the original articles there first.

To refresh this site, check out the product's `main` branch in a separate directory and run the following command from this branch.

```sh
uv run build.py /path/to/miaomory-main
```

Preview `docs/` with a static HTTP server. Check both article languages, the table of contents, the demo link, and the installation link before committing. The checked-in `docs/assets/share.jpg` is the project's GitHub sharing image.
