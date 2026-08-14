import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { AskUserQuestionCard } from "./use-ask-user-question";

vi.mock("@copilotkit/react-core/v2", () => ({
  useHumanInTheLoop: () => {},
}));

afterEach(cleanup);

const options = ["Seurat object", "Sample table"];

function renderCard(onAnswer = vi.fn()) {
  render(
    <AskUserQuestionCard
      question="Which dataset should I analyze?"
      options={options}
      onAnswer={onAnswer}
    />
  );
  return onAnswer;
}

describe("AskUserQuestionCard", () => {
  it("renders the question, options, Other, and Skip", () => {
    renderCard();

    expect(screen.getByText("Which dataset should I analyze?")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Seurat object" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sample table" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Other/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
  });

  it("calls onAnswer with the clicked option", () => {
    const onAnswer = renderCard();

    fireEvent.click(screen.getByRole("button", { name: "Sample table" }));

    expect(onAnswer).toHaveBeenCalledWith("Sample table");
  });

  it("calls onAnswer with the skip string on Skip", () => {
    const onAnswer = renderCard();

    fireEvent.click(screen.getByRole("button", { name: "Skip" }));

    expect(onAnswer).toHaveBeenCalledWith("User skipped this question.");
  });

  it("Other reveals a text input and submits the trimmed text", () => {
    const onAnswer = renderCard();

    fireEvent.click(screen.getByRole("button", { name: /Other/ }));
    const input = screen.getByPlaceholderText(/Describe your own option/);
    fireEvent.change(input, { target: { value: "  a third dataset  " } });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(onAnswer).toHaveBeenCalledWith("a third dataset");
  });

  it("Submit is disabled while the Other text is empty", () => {
    renderCard();

    fireEvent.click(screen.getByRole("button", { name: /Other/ }));

    const submit = screen.getByRole("button", { name: "Submit" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
  });
});
