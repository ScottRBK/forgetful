"""Id to title resolution for memories, tasks, documents, code artifacts and files, on PostgreSQL."""

import pytest

from tests.title_lookup_cases import (
    TestCodeArtifactTitleLookupContract as TestCodeArtifactTitleLookupContract,
)
from tests.title_lookup_cases import (
    TestDocumentTitleLookupContract as TestDocumentTitleLookupContract,
)
from tests.title_lookup_cases import (
    TestFileTitleLookupContract as TestFileTitleLookupContract,
)
from tests.title_lookup_cases import (
    TestMemoryTitleLookupContract as TestMemoryTitleLookupContract,
)
from tests.title_lookup_cases import (
    TestTaskTitleLookupContract as TestTaskTitleLookupContract,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]
