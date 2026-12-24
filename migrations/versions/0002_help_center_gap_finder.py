"""Help center gap finder: ticket and article sets, topics and searches, each visible only to its organization."""

from alembic import op

revision = "help_center_gap_finder_01"
down_revision = "0001"

TABLES = (
    "gap_finder_analyses", "gap_finder_articles", "gap_finder_topics", "gap_finder_tickets", "gap_finder_searches",
)


def upgrade() -> None:
    op.execute("""
    CREATE TABLE gap_finder_analyses (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        name text NOT NULL,
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        ticket_count int NOT NULL,
        article_count int NOT NULL,
        notice text,
        error text,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON gap_finder_analyses (org_id, id DESC);
    CREATE TABLE gap_finder_articles (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        analysis_id uuid NOT NULL REFERENCES gap_finder_analyses ON DELETE CASCADE,
        id text NOT NULL,
        position int NOT NULL,
        title text NOT NULL,
        body text NOT NULL,
        embedding vector(384),
        PRIMARY KEY (analysis_id, id)
    );
    CREATE INDEX ON gap_finder_articles (org_id);
    CREATE TABLE gap_finder_topics (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        analysis_id uuid NOT NULL REFERENCES gap_finder_analyses ON DELETE CASCADE,
        name text NOT NULL,
        terms text[] NOT NULL,
        status text NOT NULL CHECK (status IN ('missing', 'weak', 'covered')),
        coverage double precision NOT NULL,
        similarity double precision,
        score double precision NOT NULL,
        ticket_count int NOT NULL,
        article_id text,
        article_title text,
        absent text[] NOT NULL,
        state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'planned', 'written', 'ignored')),
        state_by text,
        drafting boolean NOT NULL DEFAULT false,
        run int NOT NULL DEFAULT 0,
        outline jsonb,
        outline_by text,
        outline_error text
    );
    CREATE INDEX ON gap_finder_topics (org_id);
    CREATE INDEX ON gap_finder_topics (analysis_id, id);
    CREATE TABLE gap_finder_tickets (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        analysis_id uuid NOT NULL REFERENCES gap_finder_analyses ON DELETE CASCADE,
        id text NOT NULL,
        topic_id uuid REFERENCES gap_finder_topics ON DELETE CASCADE,
        position int NOT NULL,
        title text NOT NULL,
        body text NOT NULL,
        PRIMARY KEY (analysis_id, id)
    );
    CREATE INDEX ON gap_finder_tickets (org_id);
    CREATE INDEX ON gap_finder_tickets (topic_id, position);
    CREATE TABLE gap_finder_searches (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        analysis_id uuid NOT NULL REFERENCES gap_finder_analyses ON DELETE CASCADE,
        query text NOT NULL,
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        notice text,
        results jsonb NOT NULL DEFAULT '[]',
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON gap_finder_searches (org_id);
    CREATE INDEX ON gap_finder_searches (analysis_id, id DESC);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
