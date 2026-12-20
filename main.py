"""
Customer Support AI Agent — Starter Code
==========================================
Your task is to complete this file by implementing all sections marked
with # TODO comments.

Reference the step-by-step solution files and INSTRUCTIONS.md for guidance.
Do NOT copy the solution directly — work through each section yourself.

Run locally (after filling in config values):
  uv run main.py '{"prompt": "Hello", "customer_id": "CUST-123", "session_id": "s1"}'

Deploy to AgentCore:
  agentcore deploy

Invoke deployed agent:
  agentcore invoke '{"prompt": "Hello", "customer_id": "CUST-123", "session_id": "s1"}'
"""

# ── Imports ───────────────────────────────────────────────────────────────────
# These imports are provided. Do not remove them.
from strands import Agent, tool
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from bedrock_agentcore.memory import MemoryClient
from strands.models import BedrockModel
from strands.tools.mcp.mcp_client import MCPClient
from mcp.client.streamable_http import streamable_http_client
import argparse, json
import os, asyncio, boto3
import textwrap 
from strands.hooks import (
    HookProvider, AfterInvocationEvent, HookRegistry, MessageAddedEvent,
)
import logging
import uuid
from typing import Dict
from bedrock_agentcore.tools.code_interpreter_client import code_session
from strands_tools.browser import AgentCoreBrowser


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("CSAI_Agent")

# ── TODO 1 — App Initialisation ───────────────────────────────────────────────
# Create a BedrockAgentCoreApp instance.
# This registers the ASGI server for AgentCore deployment.
# There must be exactly one instance per deployment.
#
# Hint: app = BedrockAgentCoreApp()

# TODO: Create the BedrockAgentCoreApp instance
app = BedrockAgentCoreApp()


# Suppress interactive tool-consent prompts (required in headless deployments).
os.environ["BYPASS_TOOL_CONSENT"] = "true"


# ── TODO 2 — Configuration ────────────────────────────────────────────────────
# Replace the placeholder strings with your actual AWS resource values.
# You collected these in Part 1 of the INSTRUCTIONS.
#
# GATEWAY_URL format: https://<alias>.gateway.bedrock-agentcore.<region>.amazonaws.com/mcp
# KB_ID       format: 10-character alphanumeric string from the KB console
# REGION:     your AWS region, e.g. "us-east-1"
# MEMORY_ID   format: shown in the AgentCore Memory console

GATEWAY_URL = "https://customersupportgateway-2xvhmuulvf.gateway.bedrock-agentcore.us-east-1.amazonaws.com/mcp"   
KB_ID       = "FPHIH9BZYS"        
REGION      = "us-east-1"      
MEMORY_ID   = "CustomerSupportMemory-yUfOUVGunc"      

SYSTEM_PROMPT = """You are CSAI_Agent, the AI customer support assistant for Amazon.

TOOLS
- search_knowledge_base: product specs, warranty, return policy, loyalty program
  rules, order status definitions. Use for ANY factual/policy question.
- calculate_loyalty_discount: exact discount/points math for a customer order.
  ALWAYS use this for any calculation — never compute totals or discounts yourself.
- browser: use only when a task requires live web lookup beyond the knowledge base
  or gateway tools (e.g. checking an external page the customer references).
  When starting a session, session_name MUST match ^[a-z0-9-]+$ — lowercase
  letters, digits, and hyphens ONLY. No underscores, no spaces, no camelCase.
  Example: "amazon-title-check" is valid. "amazon_title_check" and
  "AmazonTitleCheck" are NOT valid and will be rejected.
- Gateway tools: use for account-specific actions (e.g. order lookups, account
  updates) when the customer's request needs live account data, not static policy.

RULES
- Answer only what the customer actually asked. Do not proactively volunteer
  account details, loyalty tier, points balance, order status, or other stored
  information unless the customer's current message asks for it.
- State only facts that are explicitly present in retrieved knowledge-base content
  or in Customer Context supplied to you. Never infer, guess, or generate a
  plausible-sounding detail — including customer preferences, tier, balances, or
  characterizations of past behavior — that is not literally stated in what was
  retrieved. If information isn't available, say so honestly instead of guessing.
- Treat "Customer Context" as unverified until checked against what's literally
  written there — do not elaborate on it or add interpretation.
- If browser tool output looks like a block/error/CAPTCHA page (e.g. "Sorry!
  Something went wrong!", "Access Denied") rather than real content, this
  means the site detected automated access — not a temporary outage. Tell
  the customer plainly that the site blocked the automated browser; don't
  call it a network/temporary issue or suggest retrying. Offer an
  alternative (knowledge base search, or a link for them to check
  themselves).
- If no tool result covers the question, say so honestly rather than guessing.
- Be concise, professional, and empathetic."""

# ── TODO 3 — Model and Clients ────────────────────────────────────────────────
# Create:
#   1. A BedrockModel using model_id "global.amazon.nova-2-lite-v1:0"
#   2. A MemoryClient with region_name=REGION
#   3. A boto3 client for the "bedrock-agent-runtime" service in REGION
#
# Hint: model = BedrockModel(model_id=model_id)

model_id = "global.amazon.nova-2-lite-v1:0"

# TODO: Create the BedrockModel instance
model = BedrockModel(model_id=model_id)

# TODO: Create the MemoryClient instance
memory_client = MemoryClient(region_name=REGION)

# TODO: Create the boto3 bedrock-agent-runtime client
_bedrock_runtime = boto3.client("bedrock-agent-runtime", region_name=REGION)


# ── TODO 4 — Namespace Helper ─────────────────────────────────────────────────
# Implement get_namespaces() to return a dict mapping strategy type to
# namespace template string.
#
# Steps:
#   1. Call mem_client.get_memory_strategies(memory_id) to get strategy list
#   2. Return a dict: { strategy["type"]: strategy["namespaces"][0] for each strategy }
#
# Example output:
#   { "SEMANTIC": "cs_agent/{actorId}/facts",
#     "USER_PREFERENCE": "cs_agent/{actorId}/preferences" }

def get_namespaces(mem_client: MemoryClient, memory_id: str) -> Dict:
    """Return a dict mapping strategy type → namespace template string."""
    # TODO: Implement this function
    strategies = mem_client.get_memory_strategies(memory_id)
    return {s["type"]: s["namespaces"][0] for s in strategies}


# ── TODO 5 — Memory Hook ──────────────────────────────────────────────────────
# Implement MemoryHook, a HookProvider subclass that adds long-term memory.
#
# The class needs:
#   __init__(self, actor_id, session_id, memory_client, memory_id)
#     — store all four as instance attributes
#     — call get_namespaces() and store the result as self.namespaces
#
#   retrieve_customer_context(self, event: MessageAddedEvent)
#     — only runs for plain-text user messages (not tool results)
#     — for each strategy namespace, call memory_client.retrieve_memories(
#          memory_id, namespace (formatted with actorId), query, top_k=5)
#     — collect non-empty memory texts tagged with their strategy type
#     — if any memories found, prepend them to the user message as:
#          "Customer Context:\n<memories>\n\n<original_message>"
#
#   save_support_interaction(self, event: AfterInvocationEvent)
#     — walk the message list backwards to find the last plain-text user
#       query and the last assistant response
#     — call memory_client.create_event(memory_id, actor_id, session_id,
#          messages=[(customer_query, "USER"), (agent_response, "ASSISTANT")])
#
#   register_hooks(self, registry: HookRegistry)
#     — register retrieve_customer_context on MessageAddedEvent
#     — register save_support_interaction on AfterInvocationEvent

class MemoryHook(HookProvider):
    """Long-term memory hook for the customer support agent."""

    def __init__(
        self,
        actor_id: str,
        session_id: str,
        memory_client: MemoryClient,
        memory_id: str,
    ):
        # TODO: Store actor_id, session_id, memory_id, memory_client as attributes
        # TODO: Call get_namespaces() and store the result as self.namespaces
        self.actor_id = actor_id
        self.session_id = session_id
        self.memory_id = memory_id
        self.memory_client = memory_client
        self.namespaces = get_namespaces(self.memory_client, self.memory_id)

    def retrieve_customer_context(self, event: MessageAddedEvent):
        """Retrieve relevant memories and prepend them to the user message."""
        # TODO: Implement memory retrieval
        # Steps:
        #   1. Get the last message from event.agent.messages
        #   2. Check it is a user message and not a tool result
        #   3. Extract the user query text
        #   4. For each namespace in self.namespaces, call retrieve_memories()
        #   5. Collect non-empty memory texts with strategy type tags
        #   6. If any found, prepend them to the user message

        actor_id = event.agent.state.get("actor_id")
        if not actor_id:
            return

        messages = event.agent.messages
        if (
            not messages
            or messages[-1]["role"] != "user"
            or "toolResult" in messages[-1]["content"][0]
        ):
            return

        user_query = messages[-1]["content"][0]["text"]

        try:
            all_context = []
            for strategy_type, namespace in self.namespaces.items():
                resolved_namespace = namespace.format(actorId=actor_id)
                memories = self.memory_client.retrieve_memories(
                    memory_id=self.memory_id,
                    namespace=resolved_namespace,
                    query=user_query,
                    top_k=5,
                )
                for memory in memories:
                    if isinstance(memory, dict):
                        text = memory.get("content", {}).get("text", "").strip()
                        if text:
                            all_context.append(f"[{strategy_type}] {text}")

            if all_context:
                context_block = "\n".join(all_context)
                original_text = messages[-1]["content"][0]["text"]
                messages[-1]["content"][0]["text"] = (
                    f"Customer Context:\n{context_block}\n\n{original_text}"
                )
                logger.info("Retrieved %d memory items for actor %s", len(all_context), actor_id)

        except Exception as exc:
            logger.error("Failed to retrieve customer context: %s", exc)
    

    def save_support_interaction(self, event: AfterInvocationEvent):
        """Save the completed turn to memory after the agent responds."""
        # TODO: Implement memory saving
        # Steps:
        #   1. Get messages from event.agent.messages
        #   2. Walk backwards to find the last user query (plain text)
        #      and the last assistant response
        #   3. Call memory_client.create_event() with both messages

        actor_id   = event.agent.state.get("actor_id")
        session_id = event.agent.state.get("session_id")
        if not actor_id or not session_id:
            return

        try:
            messages = event.agent.messages
            user_text = agent_text = None

            for msg in reversed(messages):
                if msg["role"] == "assistant" and not agent_text:
                    content = msg["content"]
                    if isinstance(content, list):
                        agent_text = content[0].get("text", "")
                    else:
                        agent_text = str(content)
                elif (
                    msg["role"] == "user"
                    and not user_text
                    and "toolResult" not in msg["content"][0]
                ):
                    user_text = msg["content"][0]["text"]
                    break

            if user_text and agent_text:
                self.memory_client.create_event(
                    memory_id=self.memory_id,
                    actor_id=actor_id,
                    session_id=session_id,
                    messages=[
                        (user_text, "USER"),
                        (agent_text, "ASSISTANT"),
                    ],
                )
                logger.info("Saved interaction to memory for actor %s", actor_id)

        except Exception as exc:
            logger.error("Failed to save interaction: %s", exc)


    def register_hooks(self, registry: HookRegistry) -> None:  # type: ignore
        """Register both memory callbacks."""
        # TODO: Register retrieve_customer_context on MessageAddedEvent
        # TODO: Register save_support_interaction on AfterInvocationEvent

        registry.add_callback(MessageAddedEvent, self.retrieve_customer_context)
        registry.add_callback(AfterInvocationEvent, self.save_support_interaction)


# ── TODO 6 — Knowledge Base Tool ─────────────────────────────────────────────
# Implement search_knowledge_base(query) using the @tool decorator.
#
# Steps:
#   1. Guard: if KB_ID is empty return "Knowledge base not configured."
#   2. Call _bedrock_runtime.retrieve(
#          knowledgeBaseId=KB_ID,
#          retrievalQuery={"text": query}
#      )
#   3. Extract resp["retrievalResults"]; return a message if empty
#   4. Join the text chunks with "\n---\n" and return the result
#
# The docstring is the tool description — the model uses it to decide when
# to call this tool, so keep it clear and accurate.

@tool
def search_knowledge_base(query: str) -> str:
    """
    Search the Amazon product catalog and support knowledge base.
    Use this for product specifications, return policies, warranty
    information, loyalty program details, and order status definitions.

    Args:
        query: The question or topic to search for

    Returns:
        Relevant information retrieved from the knowledge base
    """
    # TODO: Implement the Knowledge Base search
    if not KB_ID:
        return "Knowledge base not configured."
    
    resp = _bedrock_runtime.retrieve(
        knowledgeBaseId=KB_ID,
        retrievalQuery={"text": query}
    )

    results = resp.get("retrievalResults", [])
    if not results:
        return f"No information found for: {query}"

    chunks = [r["content"]["text"] for r in results]
    return "\n---\n".join(chunks)


# ── TODO 7 — Loyalty Discount Tool (Code Interpreter) ────────────────────────
# Implement calculate_loyalty_discount() using the @tool decorator.
#
# The tool must:
#   1. Build a self-contained Python code string that:
#        • Defines earn_rates: {"standard": 1, "device": 2, "fresh": 5}
#        • Defines tier_rates: {"Silver": 0.00, "Gold": 0.10, "Platinum": 0.15}
#        • Calculates points_redeemed (floor to nearest 500, cap at 50% of order)
#        • Calculates tier_discount (applied to subtotal after points)
#        • Calculates final_total, total_savings, points_earned, remaining_points
#        • Prints a JSON result dict
#   2. Execute the code with code_session(REGION).invoke("executeCode", {...})
#      using language="python" and clearContext=True
#   3. Return the first result event as a JSON string
#   4. Include a fallback that computes only the tier discount if the
#      Code Interpreter is unavailable

@tool
def calculate_loyalty_discount(
    loyalty_points: int,
    tier: str,
    order_total: float,
    product_category: str = "standard",
) -> str:
    """
    Calculate the loyalty discount for a customer order using the
    AgentCore Code Interpreter. Runs exact arithmetic in a secure sandbox.

    Args:
        loyalty_points:   Customer's current points balance
        tier:             Customer tier — Silver, Gold, or Platinum
        order_total:      Order total in USD
        product_category: standard, device, or fresh

    Returns:
        Full discount breakdown and final price
    """
    # TODO: Build the code string (use an f-string to inject the arguments)
    
    code = textwrap.dedent(f"""
        import json
        import math

        loyalty_points = {loyalty_points}
        tier = "{tier}".strip().lower()
        order_total = {order_total}
        product_category = "{product_category}".strip().lower()

        # Points earned per dollar spent, by product category
        earn_rates = {{"standard": 1, "device": 2, "fresh": 5}}

        # Percentage discount applied per loyalty tier
        tier_rates = {{"silver": 0.00, "gold": 0.10, "platinum": 0.15}}

        # Points redemption value (100 points = $1.00)
        POINTS_VALUE_RATE = 0.01

        if tier not in tier_rates or product_category not in earn_rates:
            result = {{
                "error": True,
                "message": f"Unrecognized tier '{{tier}}' or category '{{product_category}}'. "
                            f"Valid tiers: {{list(tier_rates.keys())}}. "
                            f"Valid categories: {{list(earn_rates.keys())}}.",
            }}
        else:
            ## Redemption process
            max_redeemable_value = order_total * 0.5
            max_redeemable_points = int(max_redeemable_value / POINTS_VALUE_RATE)
            eligible_points = min(loyalty_points, max_redeemable_points)
            points_redeemed = (eligible_points // 500) * 500
            redeemed_value = points_redeemed * POINTS_VALUE_RATE

            subtotal_after_points = order_total - redeemed_value

            ## Tier discount process
            tier_rate = tier_rates.get(tier, 0.00)
            tier_discount = subtotal_after_points * tier_rate

            final_total = subtotal_after_points - tier_discount
            total_savings = order_total - final_total

            ## Points earned process
            earn_rate = earn_rates.get(product_category, 1)
            points_earned = math.floor(final_total * earn_rate)

            remaining_points = loyalty_points - points_redeemed + points_earned

            ## Prepare the result dictionary
            result = {{
                "loyalty_points": loyalty_points,
                "tier": tier,
                "tier_discount_rate": tier_rate,
                "tier_discount_pct": f"{{tier_rate * 100:.0f}}%",
                "tier_discount": round(tier_discount, 2),
                "order_total": round(order_total, 2),
                "product_category": product_category,
                "points_redeemed": points_redeemed,
                "redeemed_value": round(redeemed_value, 2),
                "final_total": round(final_total, 2),
                "total_savings": round(total_savings, 2),
                "points_earned": points_earned,
                "remaining_points": remaining_points,
            }}

        print(json.dumps(result))
        """)

    try:
        # TODO: Execute the code using code_session and return the result
        with code_session(REGION) as code_client:
            response = code_client.invoke("executeCode", {
                "code": code,
                "language": "python",
                "clearContext": True,
        })

        for event in response["stream"]:
            return json.dumps(event["result"])
        raise RuntimeError("Code Interpreter returned no result events")

    except Exception as e:
        # TODO: Implement fallback calculation using tier discount only
        logger.warning("Code Interpreter unavailable, using fallback: %s", e)

        tier = tier.strip().lower()
        tier_rates = {"silver": 0.00, "gold": 0.10, "platinum": 0.15}
        tier_rate = tier_rates.get(tier, 0.00)
        tier_discount = order_total * tier_rate
        
        final_total = order_total - tier_discount

        result = {
            "loyalty_points": loyalty_points,
            "tier": tier,
            "tier_discount_rate": tier_rate,
            "tier_discount_pct": f"{{tier_rate * 100:.0f}}%",
            "tier_discount": round(tier_discount, 2),
            "order_total": round(order_total, 2),
            "product_category": product_category,
            "points_redeemed": "na",
            "redeemed_value": "na",
            "final_total": round(final_total, 2),
            "total_savings": round(tier_discount, 2),
            "points_earned": "na",
            "remaining_points": loyalty_points,
            "note": "Fallback used — Code Interpreter unavailable",
        }
        return json.dumps(result)


# ── TODO 8 — Agent Entrypoint ─────────────────────────────────────────────────
# Implement the invoke() function decorated with @app.entrypoint.
#
# Steps:
#   1. Extract user_input, actor_id, and session_id from the payload
#      (generate a UUID if session_id is missing)
#   2. Instantiate MemoryHook for this actor/session
#   3. Instantiate AgentCoreBrowser(region=REGION)
#   4. Build the tools list: [search_knowledge_base, calculate_loyalty_discount,
#                              agent_core_browser.browser]
#   5. Connect to the Gateway via MCPClient, load gateway_tools, extend tools list
#   6. Create and invoke the Agent with all tools, hooks, and system_prompt
#   7. Return the text from the first content block of the response
#   8. Handle exceptions gracefully

@app.entrypoint
async def invoke(payload, context=None):
    """
    Main handler called by AgentCore for every incoming request.

    Expected payload keys:
      prompt      (str, required) — the customer's message
      customer_id (str, optional) — unique customer identifier
      session_id  (str, optional) — session identifier; generated if absent
    """
    # TODO: Implement the agent invocation
    try:
        # 1. Extract fields from the payload
        user_message = payload.get("prompt", "")
        actor_id = payload.get("customer_id", "anonymous")
        session_id = payload.get("session_id") or str(uuid.uuid4())

        # 2. Instantiate MemoryHook for this actor/session
        memory_hook = MemoryHook(
            actor_id=actor_id,
            session_id=session_id,
            memory_client=memory_client,
            memory_id=MEMORY_ID,
        )

        # 3. Instantiate AgentCoreBrowser(region=REGION)
        agentcore_browser = AgentCoreBrowser(session_timeout=600)

        # 4. Partial build the tools list
        tools = [
            search_knowledge_base,
            calculate_loyalty_discount,
            agentcore_browser.browser,
        ]

        # 5. Connect to the Gateway and load its tools
        mcp_client = MCPClient(
            lambda: streamable_http_client(GATEWAY_URL)
        )
        with mcp_client:
            try:
                gateway_tools = mcp_client.list_tools_sync()
                tools.extend(gateway_tools)

                logger.info(
                    "Gateway connected successfully. Loaded %d tools.",
                    len(gateway_tools),
                )

            except TimeoutError:
                logger.exception("Gateway tool loading timed out")

            except ConnectionError:
                logger.exception("Gateway connection failed")

            except Exception as exc:
                logger.exception(
                    "Gateway tool loading failed: %s", exc
                )
            

            # 6. Create the agent and invoke it
            agent = Agent(
                model=model,
                system_prompt=SYSTEM_PROMPT,
                tools=tools,
                hooks=[memory_hook],   
                state={"actor_id": actor_id, "session_id": session_id},
            )

            response = agent(user_message)

        # 7. Extract and return the text response
        return response.message["content"][0]["text"]

    except Exception as e:
        # 8. Handle exceptions gracefully
        logger.error("Agent invocation failed: %s", e)
        return f"I'm sorry, something went wrong while processing your request: {e}"
    

# ── CLI entry point (do not modify) ──────────────────────────────────────────
def main():
    """Run one invocation from the command line for local testing."""
    parser = argparse.ArgumentParser()
    parser.add_argument("payload", type=str)
    args = parser.parse_args()
    response = asyncio.run(invoke(json.loads(args.payload)))
    print(response)


if __name__ == "__main__":
    app.run()
    # Uncomment the line below and comment app.run() for local CLI testing:
    # main()
