"""The research graph behind market insights.

A brief needs news, prices and filings, and nothing that reaches into a user's
account or workspace, so the graph binds the web, market-data and SEC tools
alone. Each brief is one run that nobody resumes or steers: no checkpointer,
no store, no runtime context.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from langchain.agents import create_agent
from langchain.agents.middleware.types import AgentMiddleware, ToolCallRequest
from langchain_anthropic.middleware import AnthropicPromptCachingMiddleware
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from harness.agent.limits import UNBOUNDED_RECURSION_LIMIT
from harness.agent.middleware import (
    CompactionMiddleware,
    EmptyToolCallRetryMiddleware,
    ReasoningCompatibilityMiddleware,
    RepeatCallGuardMiddleware,
    ToolArgumentParsingMiddleware,
    ToolErrorHandlingMiddleware,
    ToolResultNormalizationMiddleware,
)
from harness.agent.middleware.system_prompt_caching import (
    SystemPromptCacheMiddleware,
)
from harness.agent.state import DeltaAgentState
from harness.agent.turn import build_model_resilience_middleware, turn_model
from harness.config import AgentConfig
from src.tools.market_data.tool import (
    get_company_overview,
    get_daily_prices,
    get_market_overview,
    get_options_chain,
    get_quote,
    screen_stocks,
)
from src.tools.sec.tool import get_sec_filing
from src.server.pack_api.web import get_web_search_tool, web_fetch_tool

# WebSearch calls one brief may make. Each call bills a search-provider credit,
# and a brief has no step cap, so a run with a broad prompt could spend dozens.
INSIGHT_SEARCH_BUDGET = 5

SEARCH_BUDGET_REFUSAL = (
    "Not run: this brief's WebSearch budget of {count} calls is used up. Use "
    "the pages you already fetched, or the market-data and SEC tools, and answer "
    "with what you have."
)


class SearchBudgetMiddleware(AgentMiddleware):
    """Refuses WebSearch past a fixed budget counted from the run's own history."""

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        call = request.tool_call
        if call.get("name") != "WebSearch":
            return await handler(request)
        state = request.state if isinstance(request.state, dict) else {}
        used = sum(
            1
            for m in state.get("messages") or ()
            if isinstance(m, ToolMessage) and m.name == "WebSearch"
        )
        if used >= INSIGHT_SEARCH_BUDGET:
            return ToolMessage(
                content=SEARCH_BUDGET_REFUSAL.format(count=INSIGHT_SEARCH_BUDGET),
                tool_call_id=call.get("id"),
                name="WebSearch",
                status="error",
            )
        return await handler(request)


INSIGHT_RESEARCH_PROMPT = (
    "You research financial markets for a market brief covering the US, Hong "
    "Kong and mainland China (A-share) markets. Use WebSearch for news and "
    "current events (in Chinese for mainland and Hong Kong stories when "
    "useful), WebFetch to read a page in full, and the market-data and SEC "
    "tools for prices, company data and filings. Make at most "
    f"{INSIGHT_SEARCH_BUDGET} WebSearch calls, with broad queries that cover "
    "several stories, and report only what your sources support. Write the "
    "brief in English, ending the summary with a Chinese translation."
)


def insight_tools(config: AgentConfig) -> list[Any]:
    return [
        get_web_search_tool(
            max_search_results=10,
            time_range=None,
            verbose=False,
            provider=config.search_api,
            depth=config.search_depth,
        ),
        web_fetch_tool,
        get_sec_filing,
        get_quote,
        get_daily_prices,
        get_company_overview,
        get_market_overview,
        get_options_chain,
        screen_stocks,
    ]


def background_client(config: AgentConfig) -> Any:
    """The Background model's client, or the main model's when none is named.

    A client ``resolve_llm_config`` already built (BYOK, OAuth) is the one this
    user's credentials reach, so it wins over building from the name.
    """
    if config.llm_client is not None or config.llm is None or not config.llm.background:
        return config.get_llm_client()
    from src.llms import create_llm
    from src.llms.llm import ensure_model_in_manifest

    # A name missing from models.json is a custom model with no resolvable BYOK
    # key, or a typo: raise the neutral error, not the factory's generic one.
    ensure_model_in_manifest(config.llm.background)
    return create_llm(config.llm.background, cache_key=config.cache_key)


def build_insight_graph(config: AgentConfig) -> Any:
    turn = turn_model(config, None, background_client(config), background=True)

    middleware = [
        m
        for m in [
            # Ahead of the tool wrappers, as in the chat stacks. With no step cap,
            # it ends a loop before the generation timeout discards the brief.
            RepeatCallGuardMiddleware(),
            SearchBudgetMiddleware(),
            ToolArgumentParsingMiddleware(),
            ToolErrorHandlingMiddleware(),
            ToolResultNormalizationMiddleware(),
            # A brief can fetch enough pages to fill the window.
            CompactionMiddleware.for_agent(config),
            build_model_resilience_middleware(config, turn),
            AnthropicPromptCachingMiddleware(unsupported_model_behavior="ignore"),
            SystemPromptCacheMiddleware(),
            EmptyToolCallRetryMiddleware(),
            PatchToolCallsMiddleware(),
            # Inside model resilience, so it sanitizes against the model a
            # fallback actually calls.
            ReasoningCompatibilityMiddleware(),
        ]
        if m is not None
    ]

    return create_agent(
        turn.client,
        system_prompt=INSIGHT_RESEARCH_PROMPT,
        tools=insight_tools(config),
        middleware=middleware,
        state_schema=DeltaAgentState,
    ).with_config({"recursion_limit": UNBOUNDED_RECURSION_LIMIT})
