import React, { useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { loginUser } from '../actions/authActions';
import { useNavigate } from 'react-router-dom';
import './Login.css';

const Login = ({ hostedAuth }) => {
  const [formData, setFormData] = useState({
    email: '',
    password: '',
  });
  const [errors, setErrors] = useState({});
  const [isLoading, setIsLoading] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  const dispatch = useDispatch();
  const navigate = useNavigate();
  const localError = useSelector(state => state.auth.error);
  const error = hostedAuth ? null : localError;

  const handleChange = (e) => {
    setFormData({ ...formData, [e.target.name]: e.target.value });
    // Clear error when user starts typing
    if (errors[e.target.name]) {
      setErrors({
        ...errors,
        [e.target.name]: ''
      });
    }
  };

  const validateForm = () => {
    const newErrors = {};

    if (!hostedAuth?.updating && !formData.email.trim()) {
      newErrors.email = 'Email is required';
    } else if (!hostedAuth?.updating && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(formData.email)) {
      newErrors.email = 'Please enter a valid email address';
    }

    if (!formData.password) {
      newErrors.password = 'Password is required';
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    
    if (!validateForm()) {
      return;
    }

    setIsLoading(true);
    try {
      if (hostedAuth) await hostedAuth.signIn(formData);
      else {
        await dispatch(loginUser(formData));
        navigate('/team');
      }
    } catch (err) {
      if (!hostedAuth) console.error('Login failed:', err);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="login-container">
      <div className="login-form">
        <div className="form-header">
          <h2>{hostedAuth?.updating ? 'New password' : hostedAuth ? 'Owner sign-in' : 'Welcome Back'}</h2>
          <p className="form-subtitle">{hostedAuth?.updating ? 'Choose a new password for your account' : hostedAuth ? 'Sign in to view your saved FPL squad' : 'Sign in to access your FPL team and AI insights'}</p>
        </div>
        
        <form noValidate onSubmit={handleSubmit} className="auth-form">
          {!hostedAuth?.updating && <div className="form-group">
            <label htmlFor="email">Email Address</label>
            <input
              type="email"
              autoComplete="email"
              id="email"
              name="email"
              value={formData.email}
              onChange={handleChange}
              className={errors.email ? 'error' : ''}
              placeholder="Enter your email address"
              disabled={isLoading || hostedAuth?.busy}
            />
            {errors.email && <span className="error-message">{errors.email}</span>}
          </div>}

          <div className="form-group">
            <label htmlFor="password">Password</label>
            <div className="password-input-container">
              <input
                type={showPassword ? 'text' : 'password'}
                id="password"
                autoComplete={hostedAuth?.updating ? "new-password" : "current-password"}
                name="password"
                value={formData.password}
                onChange={handleChange}
                className={errors.password ? 'error' : ''}
                placeholder="Enter your password"
                disabled={isLoading || hostedAuth?.busy}
              />
              <button
                type="button"
                className="password-toggle"
                onClick={() => setShowPassword(!showPassword)}
                disabled={isLoading || hostedAuth?.busy}
              >
                {showPassword ? '👁️' : '👁️‍🗨️'}
              </button>
            </div>
            {errors.password && <span className="error-message">{errors.password}</span>}
          </div>

          {error && (
            <div className="error-message general-error">
              {typeof error === 'string' ? error : error.message || 'Login failed'}
            </div>
          )}

          <button type="submit" className="login-btn" disabled={isLoading || hostedAuth?.busy}>
            {isLoading ? (
              <>
                <span className="spinner"></span>
                {hostedAuth?.updating ? 'Saving…' : 'Signing In...'}
              </>
            ) : (
              hostedAuth?.updating ? 'Save password' : 'Sign In'
            )}
          </button>
        </form>

        {hostedAuth ? <div className="register-link">
          {!hostedAuth.updating && <button type="button" disabled={isLoading || hostedAuth.busy}
            onClick={() => hostedAuth.reset(formData.email)}>Reset password</button>}
          {hostedAuth.message && <p role="status">{hostedAuth.message}</p>}
        </div> : <><div className="register-link">
          <p>Don't have an account? <a href="/register">Create one here</a></p>
        </div>

        <div className="demo-credentials">
          <h4>Demo Account</h4>
          <p>Email: test2@test.com</p>
          <p>Password: (ask for demo password)</p>
        </div></>}
      </div>
    </div>
  );
};

export default Login;