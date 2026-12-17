from langchain_core.tools import tool
from langgraph.graph import StateGraph


@tool("delete_item")
def remove():
    pass


graph = StateGraph(dict)
