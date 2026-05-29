from langchain.chat_models import BaseChatModel
from langchain_core.outputs import ChatResult, ChatGeneration
from langchain_core.messages import AIMessage, BaseMessage


class MockModel(BaseChatModel):
    """A mock LLM that responds based on keyword matching.

    The response is selected from a dictionary where keys are keywords
    that appear in the query and values are the simulated output.
    """

    responses: dict[str, str] = {}
    default_response: str = ""

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager=None,
        **kwargs,
    ) -> ChatResult:
        query = messages[-1].content if messages else ""
        query_lower = query.lower()  # type: ignore

        for keyword, response in self.responses.items():
            if keyword.lower() in query_lower:
                break
        else:
            response = self.default_response

        generation = ChatGeneration(message=AIMessage(content=response))
        return ChatResult(generations=[generation])

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "mock-model"


model = MockModel(
    responses={
        "hello": "Hi there! How can I help with your scRNA-seq analysis today?",
    },
    default_response="I am a mock model with limited responses.",
)
