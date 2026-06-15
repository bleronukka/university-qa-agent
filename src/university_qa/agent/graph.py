"""Builds the LangGraph ``StateGraph`` from the nodes.

This file is the single place that describes the agent's control flow. The nodes
themselves know nothing about the graph; they just take state and return updates.
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from ..db import Database
from ..llm.base import LLMClient
from .nodes import AgentNodes
from .state import AgentState


def build_agent_graph(
    llm: LLMClient,
    db: Database,
    *,
    max_attempts: int = 3,
) -> CompiledStateGraph:
    """Wire the nodes into a compiled, runnable graph.

    The schema is introspected once here and captured by the nodes, so the
    graph carries no hard-coded knowledge of the database structure.
    """
    schema = db.schema_description()
    nodes = AgentNodes(llm=llm, db=db, schema=schema, max_attempts=max_attempts)

    graph = StateGraph(AgentState)

    graph.add_node("generate_sql", nodes.generate_sql)
    graph.add_node("validate_sql", nodes.validate_sql)
    graph.add_node("execute_sql", nodes.execute_sql)
    graph.add_node("inspect_results", nodes.inspect_results)
    graph.add_node("synthesize_answer", nodes.synthesize_answer)
    graph.add_node("handle_failure", nodes.handle_failure)

    graph.add_edge(START, "generate_sql")

    graph.add_conditional_edges(
        "generate_sql",
        nodes.route_after_generate,
        {
            "validate": "validate_sql",
            "clarify": END,            # answer (clarification) already set
            "fail": "handle_failure",
        },
    )
    graph.add_conditional_edges(
        "validate_sql",
        nodes.route_after_validate,
        {
            "execute": "execute_sql",
            "retry": "generate_sql",   # self-correction loop
            "fail": "handle_failure",
        },
    )
    graph.add_conditional_edges(
        "execute_sql",
        nodes.route_after_execute,
        {
            "inspect": "inspect_results",
            "retry": "generate_sql",   # self-correction loop
            "fail": "handle_failure",
        },
    )
    graph.add_edge("inspect_results", "synthesize_answer")
    graph.add_edge("synthesize_answer", END)
    graph.add_edge("handle_failure", END)

    return graph.compile()
