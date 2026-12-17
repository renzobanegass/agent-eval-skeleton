from pydantic_ai import Agent as Assistant

agent = Assistant("test")


@agent.tool_plain
def get_invoice():
    return "ID-123"


@agent.tool(requires_approval=True)
async def send_invoice(ctx):
    raise AssertionError("never call")
