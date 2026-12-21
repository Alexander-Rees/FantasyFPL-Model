import React, { useState, useRef, useEffect } from "react";
import { Link } from "react-router-dom";
import axios from "axios";
import "./RAGChat.css";

const llmApiUrl = (process.env.REACT_APP_LLM_API_URL || "http://localhost:5002").replace(/\/$/, "");

async function askAgent(query, signal) {
  const token = localStorage.getItem("token");
  if (!token) throw new Error("Please sign in again to use the assistant.");
  const headers = { Authorization: `Bearer ${token}` };
  const response = await axios.post(`${llmApiUrl}/api/v1/agent/chat`, { query }, {
    headers: { ...headers, Prefer: "respond-async" }, timeout: 10000, signal
  });
  if (response.status !== 202) return response;
  const deadline = Date.now() + 75000;
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    if (signal.aborted || localStorage.getItem("token") !== token) throw new Error("Session changed");
    const { data } = await axios.get(
      `${llmApiUrl}/api/v1/agent/jobs/${encodeURIComponent(response.data.jobId)}`,
      { headers, signal, timeout: 8000 }
    );
    if (data.status === "succeeded") return { data: data.result };
    if (data.status !== "running") throw new Error(data.error || "Assistant unavailable.");
  }
  throw new Error("The assistant timed out. Please try again.");
}

function askArticles(query, teamContext) {
  const body = { query, include_sources: true };
  if (teamContext) {
    body.user_context = {
      team_players: teamContext.players || [],
      budget: teamContext.budget,
      free_transfers: teamContext.freeTransfers,
    };
  }
  return axios.post(`${llmApiUrl}/api/v1/query`, body, { headers: { Authorization: null } });
}

const RAGChat = ({ teamContext, agent = false }) => {
  const [query, setQuery] = useState("");
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const messagesEndRef = useRef(null);
  const pending = useRef(null);
  useEffect(() => () => pending.current?.abort(), []);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!query.trim() || loading) return;

    const userMessage = query.trim();
    setQuery("");
    setError("");
    setLoading(true);

    // Add user message to chat
    const newMessages = [...messages, { role: "user", content: userMessage }];
    setMessages(newMessages);

    const controller = new AbortController();
    pending.current = controller;
    try {
      const response = await (agent ? askAgent(userMessage, controller.signal) : askArticles(userMessage, teamContext));
      if (!response.data?.answer) throw new Error("No answer was returned. Please try again.");

      // Add assistant response
      setMessages([
        ...newMessages,
        {
          role: "assistant",
          content: response.data.answer,
          sources: response.data.sources || [],
          trace: agent ? response.data.trace : null,
        },
      ]);
    } catch (err) {
      if (controller.signal.aborted) return;
      const detail = err.response?.data?.detail;
      setError(
        err.response?.status === 401 ? "Please sign in again to use the assistant." :
        typeof detail === "string" ? detail :
        err.message || "The assistant is unavailable. Please try again."
      );
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  };

  const handleKeyPress = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  const clearChat = () => {
    setMessages([]);
    setError("");
  };

  return (
    <div className="rag-chat-container">
      <div className="rag-chat-header">
        <h3>🤖 FPL AI Assistant</h3>
        <p className="rag-chat-subtitle">
          {agent ? "Ask about your squad and see which tools the assistant used." :
            "Ask questions about captaincy, transfers, players, and more!"}
        </p>
        <Link className="rag-mode-link" to={agent ? "/team" : "/assistant"}>
          {agent ? "← Back to team and article chat" : "Open assistant with team tools →"}
        </Link>
        {messages.length > 0 && (
          <button disabled={loading} onClick={clearChat} className="clear-chat-button">
            Clear Chat
          </button>
        )}
      </div>

      <div className="rag-chat-messages">
        {messages.length === 0 ? (
          <div className="rag-chat-empty">
            <p>💡 Try asking:</p>
            <ul>
              <li>"Who should I captain this gameweek?"</li>
              <li>"What are the best transfer options?"</li>
              <li>"Which players are in good form?"</li>
              <li>"Should I use my wildcard?"</li>
            </ul>
          </div>
        ) : (
          messages.map((msg, idx) => (
            <div
              key={idx}
              className={`rag-message rag-message-${msg.role} ${
                msg.error ? "rag-message-error" : ""
              }`}
            >
              <div className="rag-message-content">
                {msg.role === "user" ? (
                  <strong>You:</strong>
                ) : (
                  <strong>AI Assistant:</strong>
                )}
                <p>{msg.content}</p>
                {msg.trace?.length > 0 && (
                  <details className="rag-trace">
                    <summary>Tool activity ({msg.trace.length})</summary>
                    <ol>
                      {msg.trace.map(({ tool, status }, i) => (
                        <li key={i}><code>{tool}</code> — {status}</li>
                      ))}
                    </ol>
                  </details>
                )}
                {msg.sources && msg.sources.length > 0 && (
                  <div className="rag-sources">
                    <strong>Sources:</strong>
                    <ul>
                      {msg.sources.slice(0, 3).map((source, i) => (
                        <li key={i}>
                          {/^https?:\/\//i.test(source.url) ? (
                            <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a>
                          ) : source.title}
                          {source.gameweek > 0 && ` (GW${source.gameweek})`}
                          {source.relevance != null && (
                            <span className="relevance">
                              {" "}
                              - {Math.round(source.relevance * 100)}% relevant
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            </div>
          ))
        )}
        {loading && (
          <div className="rag-message rag-message-assistant">
            <div className="rag-message-content">
              <strong>AI Assistant:</strong>
              <p className="rag-loading">
                <span className="rag-loading-dots">
                  <span>.</span>
                  <span>.</span>
                  <span>.</span>
                </span>
              </p>
            </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {error && <div role="alert" className="rag-error">{error}</div>}

      <form onSubmit={handleSubmit} className="rag-chat-input-form">
        <textarea
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyPress={handleKeyPress}
          placeholder="Ask a question about FPL..."
          className="rag-chat-input"
          rows="2"
          disabled={loading}
        />
        <button
          type="submit"
          className="rag-chat-submit"
          disabled={loading || !query.trim()}
        >
          {loading ? "Sending..." : "Send"}
        </button>
      </form>
    </div>
  );
};

export default RAGChat;

