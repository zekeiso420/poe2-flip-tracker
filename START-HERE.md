# Quick stash and GitHub Pages

Pick Divine, Exalted, Chaos or Chance, or type a currency name. Enter the quantity and press Enter to add it. Set total replaces the balance. Use My currency for pasted stacks, corrections and removals. Balances and deals stay in this browser on this site. Moving from a local file to Pages starts with separate storage.

## Publish

1. Extract this ZIP. Create a public GitHub repository with a main branch. Put the extracted contents at the repository root, including .github/workflows/pages.yml. GitHub Desktop can commit the whole folder.
2. In Settings > Pages > Build and deployment, choose GitHub Actions as the source.
3. In Settings > Secrets and variables > Actions, optionally add a repository secret POE_CONTACT for the API user agent and a repository variable POE_LEAGUE to override the default Conquerors of Wraeclast. Use the exact league name.
4. Under Actions > Refresh tracker, choose Run workflow on main. Open Settings > Pages for the site link. If the initial push ran before Pages was enabled, rerun after setup.

The workflow requests a rebuild at minute 23 each hour. Only the generated dashboard is deployed. The repository is public, so keep private data and credentials out of source files.
