# Coastal Craft gallery operations

The Captain loads the Coastal guild's gallery cog at startup. The database initializer
creates three additive gallery tables and seeds the ten known seasons. Use the existing
database backup and production startup process. The guild-scoped commands use the
existing guild command sync. Operators can inspect the queue with /gallery status
and run it immediately with /gallery sync.

Set CAPTAIN_GALLERY_GITHUB_TOKEN in the Captain server's environment to a
repository-scoped CoastalCraft/coastalcraft.github.io credential with Contents read
and write and permission to fast-forward master. Leave the secret absent to retain
the website queue without publishing. GitHub publication and live Pages verification
are tracked separately.

The worker discovers exact unique season-thread names from active and archived forum
threads. Use /gallery status to inspect the result. For any unresolved thread, verify
its ID inside photo forum 1069328702401417246 and set the corresponding gallery season
row's thread column using the existing database access process. Exactly one season
should have current set. Set known starts and ends in UTC calendar dates. The starter
configuration identifies Season 10 from the existing current and reviewed archived
Realm sources and applies the existing October 31 cutoff. Review that mapping when
the production Realm changes.

Before enabling production automatic publication, tell Coastal Craft members that
eligible Realm Stories screenshots are included in the public website gallery.
Then set CAPTAIN_GALLERY_STORIES_PUBLIC=1 in the Captain server environment.
Direct photo forum posts require express confirmation from the author or a Coastal
Operator. /gallery remove suppresses future imports of that screenshot. The optional
forum removal applies to Captain-generated copies. Cached copies and Git history can
survive a takedown.

Verify the Discord upload command and photo forum button before enabling the site's
gallerySubmissionsLive setting. The first historical import uses the existing Stories
client and checkpoints by Realm. Use /gallery status to check its progress. It
does not republish archived items to the Stories channel.
