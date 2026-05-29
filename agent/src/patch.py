try:
    import langchain_deepseek
except ImportError:
    langchain_deepseek = None


if langchain_deepseek:

    def _patched_get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = _orig_get_request_payload(self, input_, stop=stop, **kwargs)
        messages = self._convert_input(input_).to_messages()
        for msg_dict, msg_obj in zip(payload["messages"], messages):
            if msg_dict["role"] == "assistant":
                rc = msg_obj.additional_kwargs.get("reasoning_content")
                if rc:
                    msg_dict["reasoning_content"] = rc
        return payload

    from langchain_deepseek.chat_models import ChatDeepSeek
    # Patch ChatDeepSeek to preserve reasoning_content across multi-turn tool calls.
    # Without this, DeepSeek's thinking-mode models reject the second request with:
    # "The `reasoning_content` in the thinking mode must be passed back to the API."
    _orig_get_request_payload = ChatDeepSeek._get_request_payload
    ChatDeepSeek._get_request_payload = _patched_get_request_payload
