import { createClient } from '@supabase/supabase-js';

const config = process.env.HOSTED_CONFIG;
export const apiOrigin = config.API_BASE_URL;
export const { auth } = createClient(config.SUPABASE_URL, config.SUPABASE_PUBLISHABLE_KEY,
  { auth: { flowType: 'pkce' } });
