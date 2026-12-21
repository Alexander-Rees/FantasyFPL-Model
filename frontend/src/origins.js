const origin = value => value.replace(/\/$/, '');

export const apiOrigin = origin(process.env.REACT_APP_API_BASE_URL || 'http://localhost:8081');
export const flaskOrigin = origin(process.env.REACT_APP_FLASK_API_URL || 'http://localhost:5001');
export const assistantOrigin = origin(process.env.REACT_APP_LLM_API_URL || 'http://localhost:5002');
