# Customer Support AI Agent with Amazon Bedrock AgentCore

A customer support agent for a fictional Amazon-style store, built with the Strands Agents SDK and deployed on Amazon Bedrock AgentCore. It answers product and policy questions with RAG, looks up orders and processes refunds through an AgentCore Gateway, remembers customers across sessions, calculates loyalty discounts in a secure code sandbox, and can browse the live web.

> This project was completed as part of the Agentic Engineer Nanodegree (Udacity, AWS AI & ML Scholarship). This repo contains my own agent code only. Course starter files, the provided Lambda functions, and the sample product catalog are not included.

## What it does

| Capability | How it's implemented |
|---|---|
| Answer product, return, warranty, and loyalty-program questions | RAG over a Bedrock Knowledge Base (`search_knowledge_base` tool) |
| Look up orders and process refunds | Lambda functions exposed as MCP tools through an AgentCore Gateway |
| Remember customer facts and preferences across sessions | AgentCore Memory with semantic and user-preference strategies, wired in through a Strands hook |
| Calculate exact loyalty discounts | AgentCore Code Interpreter (`calculate_loyalty_discount` tool), with a fallback if the sandbox is unavailable |
| Fetch live information from websites | AgentCore Browser tool |
| Monitor errors in production | CloudWatch metric filter and alarm on `ERROR` log entries |

## Architecture

Refer to architecture.png

## Implementation highlights

### Tools

- **Knowledge base search.** Queries the Bedrock Knowledge Base through the Retrieve API and joins the returned chunks into one context block. It returns a clear message if the KB isn't configured or nothing matches.
- **Loyalty discount calculator.** Builds a small Python program from the customer's inputs and runs it in the Code Interpreter, so the arithmetic is exact instead of model-generated. The rules it applies:
  - Points are redeemable at 100 points = $1.00, capped at 50% of the order, and rounded down to the nearest 500 points.
  - The tier discount (Silver 0%, Gold 10%, Platinum 15%) is applied to the subtotal after points.
  - Points earned depend on category (standard 1x, device 2x, fresh 5x) and are calculated on the final total.
  - Unrecognized tiers or categories return a structured error instead of a wrong number.
  - If the Code Interpreter is unavailable, a fallback computes only the tier discount and labels the result as a fallback.
- **Gateway tools.** The agent connects to the AgentCore Gateway over MCP and loads the order-tracking and refund tools at request time. If tool loading fails, the error is logged and the agent continues with its remaining tools.
- **Browser.** AgentCore Browser for tasks that need a live page.

### Long-term memory

A custom `MemoryHook` (a Strands `HookProvider`) adds memory without changing the agent's core loop:

- **Before the model responds**, it retrieves the top matches from each memory namespace (semantic facts and user preferences) for that customer and prepends them to the user message as `Customer Context`.
- **After the model responds**, it saves the completed user and assistant turn so later sessions can recall it.
- **Namespaces** are read from the memory resource's strategies, so the hook adapts if strategies change.
- **Tool results** are skipped during retrieval so memory only runs on real customer messages.

### System prompt

The prompt tells the agent which tool to use for which kind of question and sets guardrails:

- Always use the calculator for math and never compute totals or discounts in the model.
- Answer only what the customer asked, and don't volunteer account details such as tier, balance, or order status unprompted.
- State only facts that appear in retrieved knowledge-base content or in `Customer Context`, and say so when information isn't available.
- Follow the browser tool's session-name format (lowercase letters, digits, hyphens).
- If a site returns a block or CAPTCHA page, say the site blocked the automated browser rather than calling it a temporary outage.

## Testing

I tested the deployed agent with six scenarios, one per capability:

| # | Scenario | What it verifies |
|---|---|---|
| 1 | Track an order by ID | Gateway and order-tracker Lambda |
| 2 | Request a refund for an order | Gateway and refund-processor Lambda |
| 3 | Ask about loyalty tier benefits | RAG against the Knowledge Base |
| 4 | Introduce myself in one session, ask the agent to recall it in a new session | Cross-session long-term memory |
| 5 | Ask for a loyalty discount on an order | Code Interpreter calculation |
| 6 | Ask for the title of a live web page | Browser tool |


### Monitoring

I created a CloudWatch metric filter on `ERROR` log entries from the AgentCore Runtime log group, plus an alarm that triggers when more than 5 errors occur within 5 minutes. 

## Setup

To run this you need your own AWS resources, created in `us-east-1`:

1. A Gateway with order-tracking and refund Lambda targets
2. A Bedrock Knowledge Base loaded with product and policy documents
3. An AgentCore Memory resource with semantic and user-preference strategies
4. Access to Amazon Nova 2 Lite in Amazon Bedrock

Set these values at the top of `main.py`:

```python
GATEWAY_URL = "https://<your-gateway>.gateway.bedrock-agentcore.us-east-1.amazonaws.com/mcp"
KB_ID       = "<your-knowledge-base-id>"
REGION      = "us-east-1"
MEMORY_ID   = "<your-memory-id>"
```

Then deploy and invoke with the AgentCore CLI:

```bash
agentcore configure
agentcore deploy
agentcore invoke '{"prompt": "Hello", "customer_id": "CUST-123", "session_id": "s1"}'
```

## Repository contents

```
.
├── README.md
├── architecture.png     # Agent architecture diagram
├── main.py              # Agent: tools, memory hook, system prompt, entrypoint
└── implementation/      # Screenshots of project implementation
```

## What I learned

- Hooks are a clean way to add memory to a Strands agent without touching the main agent loop.
- Moving calculations out of the model and into a sandbox gives results I can trust and test. However, if calculation logic is deterministic, I would opt for a plain custom tool function instead of Code Interpreter's sandboxed execution, to compute the same result with lower latency, lower cost, and one fewer failure mode to debug.
- Each external dependency (Gateway, Code Interpreter, Browser) needs its own failure path so one outage doesn't take down the whole response.

## Tech

Amazon Bedrock AgentCore (Runtime, Gateway, Memory, Code Interpreter, Browser) · Amazon Bedrock Knowledge Bases · Strands Agents SDK · Amazon Nova 2 Lite · Model Context Protocol (MCP) · AWS Lambda · Amazon CloudWatch · Python
