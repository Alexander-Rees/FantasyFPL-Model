"""
FPL Team Optimization API with PostgreSQL Database Integration
=======================================================

A comprehensive Fantasy Premier League team optimization API using enhanced ML models,
FPL-Elo-Insights data, and PostgreSQL database for user management and data persistence.

Features:
- Real-time FPL data integration
- Enhanced ML model with Elo-Insights data
- PostgreSQL database integration
- User authentication and management
- Team management with persistence
- Transfer suggestions
- Fixture analysis

Author: FPL Optimization Team
Version: 3.0.0
"""

from flask import Flask, jsonify, request
import os
from flask_cors import CORS
import requests
import pandas as pd
import numpy as np
import joblib
import json
import time
import logging
from datetime import datetime
try:
    import psycopg2
    from psycopg2 import Error
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False
    Error = Exception
import hashlib
import hmac
from re import escape
import jwt
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from cache_utils import cache_result, get_redis_client
from optimize_core import optimize_squad
from fpl_season import model_paths

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize Flask app
app = Flask(__name__)

origins = [origin.strip() for origin in os.getenv(
    "CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
).split(",") if origin.strip() and "*" not in origin]
CORS(app, origins=["^" + escape(origin) + "$" for origin in origins],
     methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
     allow_headers=["Authorization", "Content-Type"])
secret = os.environ["JWT_SECRET"]
if len(secret.strip().encode()) < 32 or secret.startswith("replace-me") or secret == "your-jwt-secret-change-in-production":
    raise RuntimeError("Configure a private JWT_SECRET of at least 32 bytes")
app.config["SECRET_KEY"] = secret


# Database Configuration from env vars
DB_CONFIG = {
    'host': os.getenv('DB_HOST', 'localhost'),
    'database': os.getenv('DB_NAME', 'postgres'),
    'user': os.getenv('DB_USER', 'postgres'),
    'password': os.getenv('DB_PASSWORD'),
    'port': int(os.getenv('DB_PORT', '5432'))
}

# FPL API Configuration
class Config:
    FPL_BASE_URL = 'https://fantasy.premierleague.com/api'
    FPL_STATIC_URL = f'{FPL_BASE_URL}/bootstrap-static/'
    FPL_FIXTURES_URL = f'{FPL_BASE_URL}/fixtures/'
    FPL_LIVE_URL = f'{FPL_BASE_URL}/event/{{}}/live/'
    FPL_PLAYER_HISTORY_URL = f'{FPL_BASE_URL}/element-summary/{{}}/'
    REQUEST_TIMEOUT = 15
    _MODEL_PATHS = model_paths()
    MODEL_PATH = _MODEL_PATHS["model"]
    TEAM_ENCODER_PATH = _MODEL_PATHS["team_encoder"]
    POSITION_ENCODER_PATH = _MODEL_PATHS["position_encoder"]
    FEATURE_COLUMNS_PATH = _MODEL_PATHS["feature_columns"]
    MODEL_VERSION = _MODEL_PATHS["version"]

app.config.from_object(Config)

# Global variables for ML model
ml_model = None
team_encoder = None
position_encoder = None
feature_columns = []

def get_db_connection():
    """Get PostgreSQL database connection"""
    if not PSYCOPG2_AVAILABLE:
        logger.warning("psycopg2 not available - database features disabled")
        return None
    try:
        sslmode = os.getenv('DB_SSLMODE', 'require')
        connection = psycopg2.connect(
            host=DB_CONFIG['host'],
            port=DB_CONFIG['port'],
            user=DB_CONFIG['user'],
            password=DB_CONFIG['password'],
            database=DB_CONFIG['database'],
            sslmode=sslmode
        )
        return connection
    except Error as e:
        logger.error(f"Error connecting to PostgreSQL: {e}")
        return None

def load_ml_model():
    """Load the enhanced ML model and encoders"""
    global ml_model, team_encoder, position_encoder, feature_columns
    
    try:
        ml_model = joblib.load(app.config['MODEL_PATH'])
        team_encoder = joblib.load(app.config['TEAM_ENCODER_PATH'])
        position_encoder = joblib.load(app.config['POSITION_ENCODER_PATH'])
        
        with open(app.config['FEATURE_COLUMNS_PATH'], 'r') as f:
            feature_columns = json.load(f)
        
        logger.info("✅ Enhanced ML Model loaded successfully!")
        logger.info(f"📊 Model features: {len(feature_columns)}")
        return True
        
    except Exception as e:
        logger.error(f"❌ Error loading ML model: {e}")
        return False

def fetch_fpl_data(endpoint, timeout=None):
    """Fetch data from FPL API with error handling"""
    try:
        response = requests.get(endpoint, timeout=timeout or app.config['REQUEST_TIMEOUT'], verify=False)
        if response.status_code == 200:
            return response.json()
        else:
            logger.error(f"FPL API error: {response.status_code}")
            return None
    except requests.exceptions.Timeout:
        logger.error("FPL API timeout")
        return None
    except Exception as e:
        logger.error(f"FPL API request failed: {e}")
        return None

def process_player_data(static_data):
    """Process FPL player data into standardized format"""
    enhanced_players = []
    
    for player in static_data['elements']:
        # Get team name
        team_name = next((team['name'] for team in static_data['teams'] if team['id'] == player['team']), 'Unknown')
        
        # Get position name
        position_map = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}
        position = position_map.get(player['element_type'], 'Unknown')
        
        enhanced_player = {
            'id': player['id'],
            'fpl_id': player['id'],
            'name': player['web_name'],
            'team': team_name,
            'position': position,
            'value': player['now_cost'] / 10,
            'total_points': player['total_points'],
            'event_points': player['event_points'],
            'form': player.get('form', 0),
            'points_per_game': player.get('points_per_game', 0),
            'selected_by_percent': player.get('selected_by_percent', 0),
            'transfers_in': player.get('transfers_in_event', 0),
            'transfers_out': player.get('transfers_out_event', 0),
            'in_dreamteam': player.get('in_dreamteam', False),
            'status': player.get('status', 'a'),
            'chance_of_playing_next_round': player.get('chance_of_playing_next_round', 100),
            'news': player.get('news', ''),
            'minutes': player.get('minutes', 0),
            'goals_scored': player.get('goals_scored', 0),
            'assists': player.get('assists', 0),
            'clean_sheets': player.get('clean_sheets', 0),
            'goals_conceded': player.get('goals_conceded', 0),
            'saves': player.get('saves', 0),
            'bonus': player.get('bonus', 0),
            'bps': player.get('bps', 0),
            'influence': player.get('influence', 0),
            'creativity': player.get('creativity', 0),
            'threat': player.get('threat', 0),
            'ict_index': player.get('ict_index', 0),
            'expected_goals': player.get('expected_goals', 0),
            'expected_assists': player.get('expected_assists', 0),
            'expected_goal_involvements': player.get('expected_goal_involvements', 0),
            'expected_goals_conceded': player.get('expected_goals_conceded', 0)
        }
        enhanced_players.append(enhanced_player)
    
    return enhanced_players

def create_ml_features(df):
    """Create ML features for prediction using the shared fpl_id-keyed module."""
    from features import add_serve_features, encode_categoricals

    df_features = df.copy()
    if "fpl_id" not in df_features.columns and "id" in df_features.columns:
        df_features["fpl_id"] = df_features["id"]
    df_features = add_serve_features(df_features)
    return encode_categoricals(df_features, team_encoder, position_encoder, fit=False)

def token_required(f):
    """Decorator to require JWT token for protected routes"""
    @wraps(f)
    def decorated(*args, **kwargs):
        token = request.headers.get('Authorization')
        if not token:
            return jsonify({'message': 'Token is missing!'}), 401
        
        try:
            if token.startswith('Bearer '):
                token = token[7:]
            data = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
            current_user_id = data['user_id']
        except:
            return jsonify({'message': 'Token is invalid!'}), 401
        
        return f(current_user_id, *args, **kwargs)
    return decorated

def internal_or_token_required(f):
    """Decorator that accepts either X-Internal-Token (service-to-service) or JWT token"""
    @wraps(f)
    def decorated(*args, **kwargs):
        # Check for internal token first (service-to-service)
        internal_token = request.headers.get('X-Internal-Token')
        expected_internal = os.getenv('INTERNAL_API_TOKEN', '').strip()
        
        if (internal_token and expected_internal and expected_internal != "dev-internal-token"
                and not expected_internal.startswith("replace-me")
                and hmac.compare_digest(internal_token.encode(), expected_internal.encode())):
            # Service-to-service call, use None for user_id
            return f(None, *args, **kwargs)
        
        # Otherwise, require JWT token
        token = request.headers.get('Authorization')
        if not token:
            return jsonify({'message': 'Token is missing!'}), 401
        
        try:
            if token.startswith('Bearer '):
                token = token[7:]
            data = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
            current_user_id = data['user_id']
        except:
            return jsonify({'message': 'Token is invalid!'}), 401
        
        return f(current_user_id, *args, **kwargs)
    return decorated

# Authentication Endpoints

@app.route('/api/auth/register', methods=['POST'])
def register():
    """Register a new user"""
    try:
        data = request.get_json()
        name = data.get('name')
        email = data.get('email')
        password = data.get('password')
        
        if not all([name, email, password]):
            return jsonify({'error': 'Missing required fields'}), 400
        
        # Hash password securely
        password_hash = generate_password_hash(password)
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Check if user already exists
        cursor.execute("SELECT id FROM user WHERE email = %s", (email,))
        if cursor.fetchone():
            return jsonify({'error': 'User already exists'}), 400
        
        # Insert new user
        cursor.execute(
            "INSERT INTO user (name, email, password) VALUES (%s, %s, %s)",
            (name, email, password_hash)
        )
        connection.commit()
        
        user_id = cursor.lastrowid
        cursor.close()
        connection.close()
        
        # Generate JWT token
        token = jwt.encode(
            {'user_id': user_id, 'email': email},
            app.config['SECRET_KEY'],
            algorithm='HS256'
        )
        
        return jsonify({
            'message': 'User registered successfully',
            'token': token,
            'user_id': user_id
        }), 201
        
    except Exception as e:
        logger.error(f"Error in register: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/auth/login', methods=['POST'])
def login():
    """Login user"""
    try:
        data = request.get_json()
        email = data.get('email')
        password = data.get('password')
        
        if not all([email, password]):
            return jsonify({'error': 'Missing email or password'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, name, email, password FROM user WHERE email = %s",
            (email,)
        )
        user = cursor.fetchone()
        
        if not user or not check_password_hash(user['password'], password):
            cursor.close()
            connection.close()
            return jsonify({'error': 'Invalid credentials'}), 401
        
        cursor.close()
        connection.close()
        
        # Generate JWT token
        token = jwt.encode(
            {'user_id': user['id'], 'email': user['email']},
            app.config['SECRET_KEY'],
            algorithm='HS256'
        )
        
        return jsonify({
            'message': 'Login successful',
            'token': token,
            'user': user
        }), 200
        
    except Exception as e:
        logger.error(f"Error in login: {e}")
        return jsonify({'error': str(e)}), 500

# Team Management Endpoints

@app.route('/api/team', methods=['GET'])
@token_required
def get_user_team(current_user_id):
    """Get user's team"""
    try:
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor(dictionary=True)
        
        # Get team info
        cursor.execute("""
            SELECT t.id, t.name, t.budget, t.created_at, t.updated_at
            FROM team t 
            WHERE t.user_id = %s
        """, (current_user_id,))
        team = cursor.fetchone()
        
        if not team:
            return jsonify({'error': 'Team not found'}), 404
        
        # Get team players
        cursor.execute("""
            SELECT p.id, p.name, p.team, p.position, p.value, p.total_points
            FROM player p
            JOIN team_players tp ON p.id = tp.player_id
            WHERE tp.team_id = %s
        """, (team['id'],))
        players = cursor.fetchall()
        
        team['players'] = players
        cursor.close()
        connection.close()
        
        return jsonify(team), 200
        
    except Exception as e:
        logger.error(f"Error in get_user_team: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/team', methods=['POST'])
@token_required
def create_team(current_user_id):
    """Create a new team for user"""
    try:
        data = request.get_json()
        team_name = data.get('name', f"Team {current_user_id}")
        budget = data.get('budget', 100.0)
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Check if user already has a team
        cursor.execute("SELECT id FROM team WHERE user_id = %s", (current_user_id,))
        if cursor.fetchone():
            return jsonify({'error': 'User already has a team'}), 400
        
        # Create team
        cursor.execute(
            "INSERT INTO team (user_id, name, budget) VALUES (%s, %s, %s)",
            (current_user_id, team_name, budget)
        )
        team_id = cursor.lastrowid
        connection.commit()
        
        cursor.close()
        connection.close()
        
        return jsonify({
            'message': 'Team created successfully',
            'team_id': team_id
        }), 201
        
    except Exception as e:
        logger.error(f"Error in create_team: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/team/players', methods=['POST'])
@token_required
def add_player_to_team(current_user_id):
    """Add player to user's team"""
    try:
        data = request.get_json()
        player_id = data.get('player_id')
        
        if not player_id:
            return jsonify({'error': 'Player ID required'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Get user's team
        cursor.execute("SELECT id FROM team WHERE user_id = %s", (current_user_id,))
        team = cursor.fetchone()
        if not team:
            return jsonify({'error': 'Team not found'}), 404
        
        team_id = team[0]
        
        # Check if player is already in team
        cursor.execute(
            "SELECT id FROM team_players WHERE team_id = %s AND player_id = %s",
            (team_id, player_id)
        )
        if cursor.fetchone():
            return jsonify({'error': 'Player already in team'}), 400
        
        # Add player to team
        cursor.execute(
            "INSERT INTO team_players (team_id, player_id) VALUES (%s, %s)",
            (team_id, player_id)
        )
        connection.commit()
        
        cursor.close()
        connection.close()
        
        return jsonify({'message': 'Player added to team successfully'}), 200
        
    except Exception as e:
        logger.error(f"Error in add_player_to_team: {e}")
        return jsonify({'error': str(e)}), 500

# FPL Data Endpoints (same as before but with database integration)

@app.route('/')
def health_check():
    """Health check endpoint"""
    return jsonify({
        'message': 'FPL Team Optimization API with PostgreSQL Database',
        'status': 'healthy',
        'version': '3.0.0',
        'model_loaded': ml_model is not None,
        'model_type': 'Enhanced Random Forest with Elo-Insights',
        'features': len(feature_columns),
        'database_connected': get_db_connection() is not None,
        'timestamp': datetime.now().isoformat(),
        'endpoints': {
            'auth_register': '/api/auth/register',
            'auth_login': '/api/auth/login',
            'team': '/api/team',
            'players': '/api/players',
            'predictions': '/api/predictions',
            'optimize': '/api/optimize',
            'transfers': '/api/transfers',
            'fixtures': '/api/fixtures'
        }
    })

@app.route('/api/players', methods=['GET'])
def get_players():
    """Get all FPL players with current data"""
    try:
        logger.info("Fetching FPL players data...")
        
        static_data = fetch_fpl_data(app.config['FPL_STATIC_URL'])
        if not static_data:
            return jsonify({"error": "Failed to fetch FPL data"}), 500
        
        players = process_player_data(static_data)
        current_gw = next((event for event in static_data['events'] if event['is_current']), None)
        
        result = {
            'current_gameweek': current_gw,
            'players': players,
            'total_players': len(players),
            'timestamp': datetime.now().isoformat()
        }
        
        logger.info(f"Successfully fetched {len(players)} players")
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Error in get_players: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/predictions', methods=['GET'])
def get_predictions():
    """Get ML predictions for all players"""
    try:
        if not ml_model:
            return jsonify({'error': 'ML model not loaded'}), 500
        
        logger.info("Generating player predictions...")
        
        static_data = fetch_fpl_data(app.config['FPL_STATIC_URL'])
        if not static_data:
            return jsonify({"error": "Failed to fetch FPL data"}), 500
        
        players = process_player_data(static_data)
        df = pd.DataFrame(players)
        
        # Create ML features
        df_features = create_ml_features(df)
        
        # Prepare features for prediction
        X = df_features[feature_columns].fillna(0)
        
        # Generate predictions
        predictions = ml_model.predict(X)
        
        # Add predictions to player data
        for i, player in enumerate(players):
            player['predicted_points'] = float(predictions[i])
            player['value_per_predicted_point'] = player['value'] / (predictions[i] + 0.1)
        
        # Sort by predicted points
        players.sort(key=lambda x: x['predicted_points'], reverse=True)
        
        result = {
            'players': players,
            'total_players': len(players),
            'model_type': 'Enhanced Random Forest with Elo-Insights',
            'top_predictions': players[:10],
            'timestamp': datetime.now().isoformat()
        }
        
        logger.info(f"Generated predictions for {len(players)} players")
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Error in get_predictions: {e}")
        return jsonify({'error': str(e)}), 500

def normalize_player(player):
    """Spring serializes player DTOs in camelCase; solver fields use snake_case."""
    row = dict(player)
    for source, target in (
        ("fplId", "fpl_id"), ("totalPoints", "total_points"),
        ("weeklyPoints", "weekly_points"), ("predictedPoints", "predicted_points"),
        ("predictedPointsVersion", "predicted_points_version"),
    ):
        if source in row:
            row.setdefault(target, row[source])
    return row


def optimization_cache_key(data, current_user_id):
    # Include costs and predictions too: a weekly retrain can reuse a model version.
    owner = current_user_id if current_user_id is not None else data.get("user_id")
    if owner is None or not data.get("players"):
        return None
    payload = {**data, "user_id": owner}
    for field in ("players", "current_team"):
        payload[field] = sorted(data.get(field) or [], key=lambda player: player["id"])
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return "optimization:v2:" + hashlib.sha256(encoded).hexdigest()


@app.route('/api/optimize', methods=['POST'])
@internal_or_token_required
def optimize_team(current_user_id):
    """Optimize team using ML predictions and constraints"""
    try:
        data = request.get_json()
        budget = data.get('budget', 100.0)
        free_transfers = data.get('free_transfers', 1)
        formation = data.get('formation', '3-4-3')
        provided_players = data.get('players', [])
        current_team = [normalize_player(p) for p in data.get('current_team') or []]
        locked_players = data.get('locked_players', [])
        avoid_players = data.get('avoid_players', [])
        cache_key = optimization_cache_key(data, current_user_id)
        redis_client = get_redis_client() if cache_key else None
        if redis_client:
            try:
                cached = redis_client.get(cache_key)
                if cached:
                    logger.info(f"Cache HIT: {cache_key}")
                    return jsonify(json.loads(cached))
            except Exception as e:
                logger.warning(f"Cache read error: {e}")
        
        logger.info(f"ML optimization request: {len(provided_players) if provided_players else 'FPL API'} players, budget: {budget}, transfers: {free_transfers}, formation: {formation}")
        
        # Get player data - either use provided players or fetch from FPL API
        if provided_players:
            players_data = [normalize_player(p) for p in provided_players]
        else:
            response = app.make_response(get_predictions())
            if response.status_code != 200:
                return response
            players_data = response.get_json()['players']

        result = optimize_squad(
            players_data=players_data,
            budget=budget,
            formation=formation,
            locked_players=locked_players,
            avoid_players=avoid_players,
            current_team=current_team,
            free_transfers=free_transfers,
        )
        if result.get('status') == 'infeasible':
            return jsonify({'error': 'No feasible squad for given constraints'}), 400
        optimal_team = result.get('optimal_team') or []
        bench = result.get('bench') or []
        total_value = result.get('total_value', 0)
        total_points = result.get('total_points', 0)
        
        # Store in cache (30 min TTL)
        if redis_client:
            try:
                redis_client.setex(cache_key, 1800, json.dumps(result))
            except Exception as e:
                logger.warning(f"Cache write error: {e}")
        
        logger.info(f"ML optimization completed: {len(optimal_team)} starting XI, {len(bench)} bench, {total_value:.1f}M value, {total_points:.1f} predicted points")
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Error in optimize_team: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

# Prometheus metrics
request_count = Counter('flask_requests_total', 'Total requests', ['route', 'code'])
request_latency = Histogram('flask_request_latency_seconds', 'Request latency', ['route'])
cache_hits = Counter('cache_hits_total', 'Cache hits', ['cache_name'])
cache_misses = Counter('cache_misses_total', 'Cache misses', ['cache_name'])

# Health endpoint
@app.route('/health', methods=['GET'])
def health():
    start = time.time()
    status = {"status": "ok"}
    
    # Check DB
    try:
        conn = get_db_connection()
        if conn:
            conn.close()
            status["database"] = "ok"
        else:
            status["database"] = "error"
    except Exception as e:
        status["database"] = f"error: {str(e)}"
    
    # Check Redis
    try:
        client = get_redis_client()
        if client:
            client.ping()
            status["redis"] = "ok"
        else:
            status["redis"] = "unavailable"
    except Exception as e:
        status["redis"] = f"error: {str(e)}"
    
    status["response_time_ms"] = int((time.time() - start) * 1000)
    return jsonify(status), 200

# Metrics endpoint
@app.route('/metrics', methods=['GET'])
def metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}

# Removed /_ml/optimize endpoint - now using /api/optimize which supports both JWT and X-Internal-Token

# Error handlers
@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Endpoint not found'}), 404

@app.errorhandler(500)
def internal_error(error):
    return jsonify({'error': 'Internal server error'}), 500

def create_app():
    if not load_ml_model():
        raise RuntimeError("Failed to load ML model")
    return app


if __name__ == "__main__":
    create_app().run(debug=False, host="127.0.0.1", port=5001)
