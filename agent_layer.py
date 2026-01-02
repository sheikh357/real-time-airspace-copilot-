import os
from typing import List, Literal, TypedDict, Dict

import httpx
from dotenv import load_dotenv
from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    AnyMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import tool
from langchain_groq import ChatGroq
from langgraph.graph import StateGraph, END

# Load environment variables from .env (GROQ_API_KEY, etc.)
load_dotenv()

# ============ CONFIG ============

# Your FastAPI + MCP server base URL (snapshot_server.py)
MCP_BASE_URL = "http://127.0.0.1:8002"

# Use a currently supported Groq model
GROQ_MODEL = "llama-3.3-70b-versatile"


# ============ TOOLS (MCP HTTP WRAPPERS) ============

@tool("flights_list_region_snapshot")
def flights_list_region_snapshot(region: str = "region_turkiye") -> dict:
    """
    MCP tool: List a trimmed snapshot of flights in a region for analysis.

    NOTE: This returns a *compressed* view to stay within LLM token limits.
    It keeps core info and at most 50 flights.

    Args:
        region: Region name, e.g. "region_turkiye".

    Returns:
        dict with: region, timestamp_readable, flight_count,
        and flights (trimmed list with a few key fields).
    """
    url = f"{MCP_BASE_URL}/mcp/flights/list_region_snapshot"
    params = {"region": region}
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        full = resp.json()

    flights = full.get("flights", []) or []

    trimmed_flights = []
    for f in flights[:50]:  # limit to first 50 flights for LLM
        trimmed_flights.append(
            {
                "icao24": f.get("icao24"),
                "callsign": (f.get("callsign") or "").strip(),
                "altitude_m": f.get("geo_altitude") or f.get("baro_altitude"),
                "speed_mps": f.get("velocity_mps"),
                "on_ground": f.get("on_ground"),
            }
        )

    return {
        "region": full.get("region"),
        "timestamp_readable": full.get("timestamp_readable"),
        "flight_count": full.get("flight_count"),
        "flights": trimmed_flights,
    }


@tool("flights_get_by_callsign")
def flights_get_by_callsign(region: str, callsign: str) -> dict:
    """
    MCP tool: Get the latest info for a specific flight by callsign.

    Args:
        region: Region name, e.g. "region_turkiye".
        callsign: Flight callsign, e.g. "PGT83JD".

    Returns:
        JSON dict with flight info and snapshot timestamps.
    """
    url = f"{MCP_BASE_URL}/mcp/flights/get_by_callsign"
    params = {"region": region, "callsign": callsign}
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


@tool("alerts_list_active")
def alerts_list_active(region: str = "region_turkiye") -> dict:
    """
    MCP tool: List currently active anomaly alerts in a region.

    Args:
        region: Region name, e.g. "region_turkiye".

    Returns:
        JSON dict with anomaly_count and anomalies[] list.
    """
    url = f"{MCP_BASE_URL}/mcp/alerts/list_active"
    params = {"region": region}
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


# ============ STATE FOR LANGGRAPH ============

class AgentState(TypedDict):
    """Conversation state shared across agents."""
    messages: List[AnyMessage]
    mode: Literal["traveler", "ops"]  # which agent is currently active


# ============ LLM + TOOL EXECUTION HELPERS ============

def make_llm_with_tools(system_prompt: str, tools: List = None):
    """
    Create a ChatGroq LLM with tools and a system prompt, and return a function
    that:
      - calls the model
      - if the model returns tool_calls, executes them
      - feeds ToolMessage(s) back
      - returns the final AIMessage with natural language content
    """
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set (check your .env file)")

    llm = ChatGroq(
        model=GROQ_MODEL,
        temperature=0.2,
        groq_api_key=api_key,
    )

    tools = tools or []
    if tools:
        llm = llm.bind_tools(tools)
    tools_by_name: Dict[str, any] = {t.name: t for t in tools}

    def run(messages: List[AnyMessage]) -> AIMessage:
        """
        Run the LLM with tool-calling loop until we get a final answer.
        """
        # prepend system prompt
        history: List[AnyMessage] = [SystemMessage(content=system_prompt)] + messages

        while True:
            ai_msg: AIMessage = llm.invoke(history)

            # If there are no tool calls, we are done
            tool_calls = getattr(ai_msg, "tool_calls", None)
            if not tool_calls:
                return ai_msg

            # Otherwise, add the AI tool-calling message
            history.append(ai_msg)

            # Execute each tool call, append ToolMessage
            for tc in tool_calls:
                name = tc.get("name")
                args = tc.get("args", {})
                tool_id = tc.get("id", name)

                tool = tools_by_name.get(name)
                if tool is None:
                    # Unknown tool: just note it and continue
                    history.append(
                        ToolMessage(
                            content=f"Tool '{name}' not found.",
                            tool_call_id=tool_id,
                        )
                    )
                    continue

                try:
                    result = tool.invoke(args)
                except Exception as e:
                    result = {"error": str(e)}

                # Add tool result back into history
                history.append(
                    ToolMessage(
                        content=str(result),
                        tool_call_id=tool_id,
                    )
                )

            # Loop again: model will see ToolMessage(s) and (hopefully) answer in natural language

    return run


# ============ DEFINE AGENT NODES ============

OPS_SYSTEM_PROMPT = """You are the Airspace Ops Analyst Agent.

You see structured JSON data from tools about flights in a region and anomaly alerts.
Your job is to:

- Summarise the region: number of flights, timestamp, any trends.
- Explain anomalies in plain language (what, why, severity).
- Be concise but clear, and DO NOT invent flights that are not in the data.
- When describing anomalies, reference callsign if available.
"""

TRAVELER_SYSTEM_PROMPT = """You are the Traveler Support Agent.

You help a traveler understand the status of their specific flight and nearby airspace,
using the tools to query flight data by callsign and, when needed, anomaly alerts.

Guidelines:
- Always ground your answer in the tool JSON (do not guess).
- Explain in simple language: position, altitude, speed, whether climbing/descending,
  and any unusual behaviour.
- If the user asks about 'other flights' or 'issues in the region', you may call
  the Ops Analyst Agent to get a summary and include that in your answer.
"""

# Agents with their toolsets
ops_tools = [flights_list_region_snapshot, alerts_list_active]
traveler_tools = [flights_get_by_callsign, alerts_list_active]

ops_llm = make_llm_with_tools(OPS_SYSTEM_PROMPT, tools=ops_tools)
traveler_llm = make_llm_with_tools(TRAVELER_SYSTEM_PROMPT, tools=traveler_tools)


def ops_agent_node(state: AgentState) -> AgentState:
    """
    Node for the Ops Analyst Agent.
    Uses tools to summarise region and anomalies.
    """
    messages = state["messages"]
    ai_msg = ops_llm(messages)
    return {"messages": messages + [ai_msg], "mode": "ops"}


def traveler_agent_node(state: AgentState) -> AgentState:
    """
    Node for the Traveler Support Agent.
    Uses tools to answer flight-specific questions.
    May decide to delegate to Ops Agent (A2A).
    """
    messages = state["messages"]
    last_human = None
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            last_human = m
            break

    # simple heuristic: if user asks about "other flights" or "issues"
    # we set mode to ops to trigger A2A after answering
    delegate_to_ops = False
    if last_human:
        text = (last_human.content or "").lower()
        if "other flights" in text or "nearby flights" in text or "issues" in text:
            delegate_to_ops = True

    ai_msg = traveler_llm(messages)
    new_messages: List[AnyMessage] = messages + [ai_msg]

    new_mode: Literal["traveler", "ops"]
    if delegate_to_ops:
        new_mode = "ops"  # this will go to ops_agent node next
        # Also add a "handover" message for context
        new_messages.append(
            HumanMessage(
                content=(
                    "Ops Agent, the traveler asked about other flights or issues "
                    "in the region. Please summarise any active alerts or unusual "
                    "behaviour in the same region as their flight."
                )
            )
        )
    else:
        new_mode = "traveler"

    return {"messages": new_messages, "mode": new_mode}


# ============ ROUTER ============

def router(state: AgentState) -> str:
    """
    Decide what happens after the Traveler agent runs:
    - If mode is 'ops', go to ops_agent.
    - Otherwise, end the graph.
    """
    if state["mode"] == "ops":
        return "ops_agent"
    return END


# ============ BUILD LANGGRAPH ============

def build_graph():
    workflow = StateGraph(AgentState)

    # Nodes
    workflow.add_node("traveler_agent", traveler_agent_node)
    workflow.add_node("ops_agent", ops_agent_node)

    # Entry: traveler first
    workflow.set_entry_point("traveler_agent")

    # Conditional edge: traveler -> (ops OR END)
    workflow.add_conditional_edges(
        "traveler_agent",
        router,
        {
            "ops_agent": "ops_agent",
            END: END,
        },
    )

    # Ops agent always ends after one response
    workflow.add_edge("ops_agent", END)

    return workflow.compile()


graph = build_graph()


# ============ SIMPLE RUN HELPERS ============

def run_traveler_query(user_text: str) -> List[AnyMessage]:
    """
    Convenience function to run a single traveler query
    through the multi-agent graph.
    """
    initial_state: AgentState = {
        "messages": [HumanMessage(content=user_text)],
        "mode": "traveler",
    }

    final_state = graph.invoke(initial_state)
    return final_state["messages"]

def run_traveler_query_text(user_text: str) -> str:
    """Return only the final AI answer text for a traveler query."""
    msgs = run_traveler_query(user_text)
    # find the last AI message
    last_ai = None
    for m in reversed(msgs):
        if isinstance(m, AIMessage):
            last_ai = m
            break
    return last_ai.content if last_ai else "(no answer)"

def run_ops_query_text(region: str) -> str:
    """
    Ask the Ops Analyst Agent directly (without going through the traveler graph)
    for a summary of a region.
    """
    prompt = (
        f"Summarise the current airspace situation for region {region}. "
        f"Use the tools to get a *high-level* view only. You will only receive a "
        f"trimmed list of flights; do NOT try to reconstruct or list every flight. "
        f"Instead, give an overall summary: approximate traffic level, how many "
        f"flights look normal vs anomalous (from alerts), and mention only the most "
        f"important 2–3 cases."
    )
    messages = [HumanMessage(content=prompt)]
    ai_msg = ops_llm(messages)
    return ai_msg.content if ai_msg and ai_msg.content else "(no ops answer)"
# ============ DEMO MAIN ============


if __name__ == "__main__":
    # DEMO 1: Traveler asking about their flight
    print("=== DEMO: Traveler basic question ===")
    msgs = run_traveler_query(
        "My flight PGT83JD is in region_turkiye. Where is it now, and is it climbing or descending?"
    )
    for m in msgs:
        who = "USER" if isinstance(m, HumanMessage) else "AI"
        print(f"[{who}] {m.content}\n")

    # DEMO 2: Traveler asking about other flights having issues
    print("\n=== DEMO: Traveler + Ops A2A question ===")
    msgs = run_traveler_query(
        "My flight PGT83JD is in region_turkiye. Are there any other flights nearby having issues?"
    )
    for m in msgs:
        who = "USER" if isinstance(m, HumanMessage) else "AI"
        print(f"[{who}] {m.content}\n")
# This is where /mcp/flights/... endpoints live
# in snapshot_server.py