-------------------------------- MODULE Grants --------------------------------
\* The grant a view's page holds while an agent edits the view's view.toml
\* under `marimo-studio open`.
\*
\* `Development._build` in _workspace_api/development.py builds the view. A
\* build that publishes replaces the publication and its grant. A build that
\* fails keeps the publication and records `named`, the capability words the
\* view.toml on disk names, when they withhold a word the publication grants
\* (`_narrowing`). A view.toml Studio cannot read names none (`_named`).
\* Either change publishes the view's record on the feed.
\*
\* `served_grant` in _delivery/published.py gives a page the publication's
\* grant narrowed to `named`. `ViewOrigin._stream_grant` in
\* _gateway/viewing.py ends each open stream whose grant no longer matches
\* when the view's record arrives, and the page opens a new one.
\*
\* Mutation selects a broken variant:
\*   "keepPublished"   a failed build leaves the publication's grant in force
\*   "unreadableKeeps" an unreadable view.toml leaves the publication's grant
\*   "silentFeed"      narrowing publishes no view record, so streams stay

CONSTANTS Words, Mutation
ASSUME Mutation \in {"none", "keepPublished", "unreadableKeeps", "silentFeed"}

VARIABLES
    words,      \* the capability words view.toml on disk lists
    readable,   \* whether Studio can read view.toml
    builds,     \* whether the next build publishes, or fails on another file
    published,  \* the words of the publication the page serves
    limited,    \* whether a failed build recorded `named`
    named,      \* the words a failed build recorded
    settled,    \* whether the latest edit's build has finished
    streams     \* the grants of the page's open streams

vars == <<words, readable, builds, published, limited, named, settled, streams>>

\* What view.toml on disk names: its words, or none when unreadable.
OnDisk == IF readable THEN words ELSE {}

\* The grant a page's request receives now (`served_grant`).
Effective == IF limited THEN published \cap named ELSE published

Init ==
    /\ words = Words /\ readable = TRUE /\ builds = TRUE
    /\ published = Words /\ limited = FALSE /\ named = {} /\ settled = TRUE
    /\ streams = {}

\* An agent writes view.toml listing `w`. `r` says whether Studio can read
\* it, and `b` whether the build publishes, which needs a readable file.
Write(w, r, b) ==
    /\ b => r
    /\ words' = w /\ readable' = r /\ builds' = b /\ settled' = FALSE
    /\ UNCHANGED <<published, limited, named, streams>>

\* The page opens a stream under the grant it holds now.
Open ==
    /\ streams' = streams \cup {Effective}
    /\ UNCHANGED <<words, readable, builds, published, limited, named, settled>>

\* What a failed build names (`_named`), and whether it narrows the
\* publication's grant (`_narrowing`).
Disk == IF ~readable /\ Mutation = "unreadableKeeps" THEN published ELSE OnDisk
Narrows == Mutation # "keepPublished" /\ ~(published \subseteq Disk)

\* The latest edit's build settles. A changed grant publishes the view's
\* record, which ends every stream opened under another grant.
Build ==
    /\ ~settled
    /\ published' = IF builds THEN words ELSE published
    /\ limited' = (~builds /\ Narrows)
    /\ named' = IF limited' THEN Disk ELSE {}
    /\ settled' = TRUE
    /\ LET grant == IF limited' THEN published' \cap named' ELSE published'
           notified == builds \/ Mutation # "silentFeed"
       IN streams' = IF notified THEN {s \in streams : s = grant} ELSE streams
    /\ UNCHANGED <<words, readable, builds>>

Next ==
    \/ \E w \in SUBSET Words, r \in BOOLEAN, b \in BOOLEAN : Write(w, r, b)
    \/ Open
    \/ Build

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ words \subseteq Words /\ readable \in BOOLEAN /\ builds \in BOOLEAN
    /\ published \subseteq Words /\ limited \in BOOLEAN /\ named \subseteq Words
    /\ settled \in BOOLEAN /\ streams \subseteq SUBSET Words

\* Once a build settles, a page's requests hold no word view.toml withholds.
GrantWithinDisk == settled => Effective \subseteq OnDisk

\* Once a build settles, no open stream holds a word view.toml withholds.
StreamsWithinDisk == settled => \A s \in streams : s \subseteq OnDisk

\* A failed build whose view.toml names every published word keeps the grant.
FailureKeepsNamed ==
    (settled /\ ~builds /\ published \subseteq OnDisk) => Effective = published
================================================================================
