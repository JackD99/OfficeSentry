"""Apps from outside Microsoft that Office Sentry recognises, by the ID Microsoft gives each, which is the same at every
client. A name proves nothing (anyone can call an app anything), so nothing is ever matched on one.

Every entry says where its ID can be checked: Microsoft's list of apps for Microsoft 365, or a page of the maker's own.
Its sign-in page counts: "Sign in with Microsoft" there gives the ID to Microsoft in the address, as ``client_id``. An
ID that couldn't be confirmed like that is left out, so not finding an app here doesn't say what it is.

A maker can have several apps for one product, so names repeat. What only one report needs to know about an app is in
that report's own module.
"""

from __future__ import annotations

from dataclasses import dataclass

AI = "ai"  # AI assistants, agents and meeting notetakers (``ai_tools``)
BACKUP = "backup"  # backups of Microsoft 365


@dataclass(frozen=True)
class KnownApp:
    app_id: str  # lower case
    name: str  # what people call the product
    maker: str
    kind: str
    source: str  # the page that confirms the ID


_LISTED = "https://learn.microsoft.com/en-us/microsoft-365-app-certification/"  # Microsoft's list
_CLAUDE = "https://support.claude.com/en/articles/12542951-enable-and-use-the-microsoft-365-connector"
_AVEPOINT = "https://www.avepoint.com/blog/manage/october-2026-updates-microsoft-ews-retirement"
_IBM = "https://www.ibm.com/support/pages/node/7286996"

APPS: tuple[KnownApp, ...] = (
    # -- AI tools, all checked on 24 December 2026 ------------------------------------------------------------------
    KnownApp("2d163c6f-ee24-4fd2-8cd0-da2066bc4e76", "adam.ai", "adam.ai", AI, _LISTED + "teams/adamai-inc"),
    KnownApp(
        "f3fd5f2a-9430-45ee-a1b8-db1dfb0360b9",
        "AI for Work",
        "Kore.ai",
        AI,
        _LISTED + "teams/koreaiazureagentmarketplace-ai-for-work",
    ),
    KnownApp("4209127b-718f-4ef4-9f24-47c4828cc6a4", "Avoma", "Avoma", AI, "https://app.avoma.com/login"),
    KnownApp(
        "e0476654-c1d5-430b-ab80-70cbd947616a", "ChatGPT", "OpenAI", AI, _LISTED + "teams/openai-llc-chatgpt-dots"
    ),
    KnownApp(
        "d7d750ad-8671-4e5f-8d14-b45b451220dc", "ChatGPT", "OpenAI", AI, _LISTED + "teams/openai-llc-chatgpt-dots"
    ),
    KnownApp("08ad6f98-a4f8-4635-bb8d-f1a3044760f0", "Claude", "Anthropic", AI, _CLAUDE),
    KnownApp("07c030f6-5743-41b7-ba00-0a6e85f37c17", "Claude", "Anthropic", AI, _CLAUDE),
    KnownApp(
        "c2995f31-11e7-4882-b7a7-ef9def0a0266",
        "Claude",
        "Anthropic",
        AI,
        _LISTED + "word/claude-by-anthropic-for-office-microsoft-365",
    ),
    KnownApp(
        "202baa96-190d-4f72-a7da-e5a73fa37277",
        "Dust",
        "Dust",
        AI,
        "https://docs.dust.tt/docs/managing-microsoft-tools",
    ),
    KnownApp("d7aacca6-bfe6-4d86-8a71-9171837d2cb1", "Fathom", "Fathom", AI, "https://fathom.video/users/sign_in"),
    KnownApp(
        "685d9120-feba-4cb0-934c-efcc69b85fc6", "Fireflies.ai", "Fireflies.ai", AI, "https://app.fireflies.ai/login"
    ),
    KnownApp("8259e194-7b17-4980-bed4-9ca360df3244", "GPT for Work", "Talarian", AI, _LISTED + "excel/wa200005502"),
    KnownApp("e78f6b53-6e97-4960-bb4b-b6d0f1e83fb9", "GPT Pro", "Witivio", AI, _LISTED + "teams/witivio-gpt-pro"),
    KnownApp(
        "10e11b29-0c5a-48ac-a182-d25c7a13cde7", "Humantic AI", "Humantic AI", AI, _LISTED + "outlook/humantic-ai-inc"
    ),
    KnownApp("558b86ca-9d94-47f4-9e50-538df8553b56", "Krisp", "Krisp", AI, "https://account.krisp.ai/sign-in"),
    KnownApp("72ca7484-2041-4f72-8bb0-1849c3eb365c", "Laxis", "Laxis", AI, "https://app.laxis.com/login"),
    KnownApp("6b62a370-6dac-41bf-bf5d-1f079eb93219", "Lindy", "Lindy", AI, "https://chat.lindy.ai/login"),
    KnownApp(
        "55b41c2c-e8d2-4c65-96e4-a67d5ab4e6a1",
        "MailMaestro",
        "Maestro Labs",
        AI,
        _LISTED + "outlook/mailmaestro-ai-email-assistant-for-outlookpowered-by-chatgptclaude",
    ),
    KnownApp("204665e2-80ae-4e63-a85d-6b9f20b72a95", "Manus", "Manus", AI, "https://manus.im/login"),
    KnownApp("3f1a3775-c192-4e8c-ae48-d70d144a46c2", "MeetGeek", "MeetGeek", AI, "https://app.meetgeek.ai/login"),
    KnownApp(
        "8f53852f-706b-4e27-a339-2862a821b8d4", "Moveworks", "Moveworks", AI, _LISTED + "teams/moveworksai-moveworks"
    ),
    KnownApp("ccc9b5bd-d6ad-4124-8192-596c278bbcfa", "Notta", "Notta", AI, "https://app.notta.ai/login"),
    KnownApp("7caa06af-66c7-4db4-95c6-aedae793935a", "Otter.ai", "Otter.ai", AI, "https://otter.ai/signin"),
    KnownApp(
        "e80953ab-1b36-4926-9ef0-bcd0985af15c",
        "Perplexity",
        "Perplexity AI",
        AI,
        _LISTED + "teams/perplexity-ai-computer",
    ),
    KnownApp("35e7f5d2-9978-464f-8710-c7a05d5b9fdf", "Read AI", "Read AI", AI, _LISTED + "teams/read-ai-inc"),
    KnownApp("247a8c1c-e511-41dd-9517-611a4e68e782", "Reclaim.ai", "Reclaim.ai", AI, _LISTED + "saas/reclaim-ai"),
    KnownApp("6fbc7944-c8bb-41c2-9628-c5b71150c290", "Sembly AI", "Sembly AI", AI, _LISTED + "teams/sembly-ai-inc"),
    KnownApp(
        "a0dd98e1-2810-4446-abba-2b79b3e552ba", "Siesta AI", "Siesta AI", AI, _LISTED + "teams/siestaai-siesta-ai"
    ),
    KnownApp(
        "93f0e061-14d4-4626-b444-f5cfe0655f59",
        "TeamsMaestro",
        "Maestro Labs",
        AI,
        _LISTED + "teams/mailmaestro-ai-meeting-notes-teamsmaestro",
    ),
    KnownApp(
        "9f3a0076-44f5-41dc-a232-a709243aa892", "Wordsmith AI", "Wordsmith AI", AI, _LISTED + "teams/wordsmith-ai"
    ),
    # -- Backup -----------------------------------------------------------------------------------------------------
    *(
        KnownApp(app_id, "AvePoint Cloud Backup", "AvePoint", BACKUP, _AVEPOINT)
        for app_id in (
            # All permissions, then Exchange only, for each of AvePoint's own clouds.
            "c21d796d-56a5-4305-a7df-047371fa9fd7",
            "b14c93d6-47fe-4ace-afcd-006fc1fbfabb",
            "445af094-57b9-47fb-ae7e-1881190dd71c",
            "c52e33dd-7019-4d42-8476-8842b17dac2e",
            "4fa91893-bb1f-4cfd-bb88-18e7b00b8c1a",
            "0db11a07-da70-4d27-b205-90688106e3b6",
            "7ba47328-7958-44b8-9ac5-1e9ba644c161",
            "bb6028da-9be8-44bd-89ed-76f92aae0114",
            "46bcfd39-a388-458d-ace1-40c42b432ac6",
            "9b0189ab-b4ed-4a57-84d0-97d9f857fa64",
            "8ccdeabe-491d-44d8-b311-16567f9e9aed",
            "a17ecac1-8eed-460e-92db-fb847b0579c0",
        )
    ),
    KnownApp(
        "4d69a8e1-9c38-4b33-b76f-9d59b5ae051b",
        "AvePoint Cloud Backup",
        "AvePoint",
        BACKUP,
        f"{_LISTED}saas/avepoint-inc-cloud-backup-for-microsoft-365",
    ),
    KnownApp(
        "bea75f7a-2505-46e8-9bf6-d3f7da9c9da7",
        "Barracuda Cloud-to-Cloud Backup",
        "Barracuda",
        BACKUP,
        "https://documentation.campus.barracuda.com/wiki/spaces/BCCB/pages/757137423/Offboarding+Guide+for+Cloud-to-Cloud+Backup",
    ),
    KnownApp(
        "506e08f9-6e9a-4da4-942b-a099a03644ae",
        "ConnectWise Cloud Backup (SkyKick)",
        "ConnectWise",
        BACKUP,
        "https://status.connectwise.com/pages/incident/619cf82551fec9053d612f09/6ad263692dc48705ab3da2cb",
    ),
    KnownApp("2322212f-64fa-4c23-b362-1fd03c7c64f4", "IBM Storage Protect for Cloud", "IBM", BACKUP, _IBM),
    KnownApp("d73714cd-7481-439b-b881-361b8e9357c5", "IBM Storage Protect for Cloud", "IBM", BACKUP, _IBM),
    KnownApp(
        "d03c17c3-8fe0-4ce6-b060-d3e318817798",
        "NetBackup SaaS Protection",
        "Veritas",
        BACKUP,
        f"{_LISTED}saas/veritas-technologies-llc-netbackup-saas-protection",
    ),
    KnownApp(
        "937de2f7-fd22-4848-b52d-5236f3c8e43f",
        "Alcion",
        "Alcion",
        BACKUP,
        f"{_LISTED}saas/alcion-inc-m365-backup",
    ),
)

_BY_ID = {a.app_id: a for a in APPS}


def by_id(app_id: object, kind: str | None = None) -> KnownApp | None:
    """The app with this ID, in any case, when it's known and of this ``kind``."""
    found = _BY_ID.get(app_id.lower()) if isinstance(app_id, str) else None
    return found if found is not None and kind in (None, found.kind) else None
