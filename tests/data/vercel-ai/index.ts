import {tool, ToolLoopAgent} from "ai";
const readOrder = tool({});
const agent = new ToolLoopAgent({tools: {readOrder, payOrder: tool({})}});
