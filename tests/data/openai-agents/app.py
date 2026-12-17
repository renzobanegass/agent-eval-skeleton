from agents import Agent, function_tool
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter


@function_tool(name_override="search_orders")
def search():
    pass


agent = Agent(name="test", tools=[search])
exporter = OTLPSpanExporter()
