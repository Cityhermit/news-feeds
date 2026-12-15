# news-feeds

A personal news page. Every half hour a GitHub Action reads the feeds listed in `feeds.opml`, collects the latest headlines into `site/data.json`, and publishes `site/` with GitHub Pages.

To change the sources, edit `feeds.opml`. The page rebuilds itself after each change.
