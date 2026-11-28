# Repository setup and publication

Repository: `spookerelli-commits/besen-ocular-evse-home-assistant`.
The manifest now uses the confirmed owner and repository links. The older
`GITHUB_USERNAME` placeholders have been removed from the manifest.

The current source version is v0.3.5. Source publication, versioned release
archives and deployment are separate steps. Existing v0.3.4 ZIPs do not include
the new fixes or dashboard example and must not be relabelled as v0.3.5.

When the user chooses to publish later:

1. Review the complete diff and run `python -B -m unittest discover -s tests -v`.
   Also compile Python, parse JSON and check `git diff --check`.
2. Validate the built-in dashboard on an explicitly approved HA test installation;
   local example tests are not a substitute for frontend/recorder/hardware tests.
3. Review session-statistics metadata changes and release notes. Do not silently
   delete or rewrite an existing user's statistics.
4. Commit and push only when authorised. Confirm the Tests workflow passes.
5. Build new versioned install/source archives from the chosen commit, excluding
   `.git`, caches, credentials and local entity mappings/rendered dashboards.
   Do not relabel the old v0.3.4 archives as v0.3.5.
6. Create the matching GitHub release if wanted and validate its Marketplace
   repository metadata. Keep experimental/pre-release status until wider
   charger/firmware validation supports changing it.

Marketplace is built into Home Assistant 2026.11+, under Settings > Marketplace.
Older HA installations may still use HACS. Keep `hacs.json`: Marketplace uses
that metadata filename too. See the current
[Marketplace publishing documentation](https://contributors.home-assistant.io/marketplace/).
