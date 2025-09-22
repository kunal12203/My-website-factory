# backend/app/api/endpoints/generate.py

import asyncio
import json
import traceback
import re
import aiofiles
import os
from fastapi import APIRouter, HTTPException, BackgroundTasks
from app.models import GenerateRequest
from app.agents.base_agent import AIAgent
from app.agents.ai_clients import get_client
from app.services import (
    file_handler,
    component_tester,
    e2e_tester,
    knowledge_base,
)

router = APIRouter()
MAX_BUILD_ATTEMPTS = 7

# --- AGENT PROMPTS ---

QA_ENGINEER_PROMPT = """You are an expert QA Engineer AI specializing in writing simple, effective end-to-end tests using Playwright.

**Your Task:** You will be given a list of page paths that have been generated for a new website. Your job is to write a single Playwright test file that performs a basic health check on each page.

**CRITICAL RULES:**
1.  The test MUST iterate through the provided list of page paths.
2.  For each page, it MUST navigate to the page (`page.goto(path)`).
3.  For each page, it MUST check that the page title is not empty (`await expect(page).toHaveTitle(/./)`) to confirm it loaded.
4.  Your entire response MUST be ONLY a single JSON object with 'filename' and 'content' keys.
5.  The filename MUST be `tests/health-check.spec.ts`.

**Example Input:** `{"pages": ["/", "/about", "/contact"]}`
"""

# This prompt is enhanced to use the code of previously generated components as context.
FULL_STACK_DEVELOPER_PROMPT = """You are an expert Full-Stack Developer specializing in creating self-contained, production-ready React components using Next.js, TypeScript, and Tailwind CSS.

**Your Task:** You will receive a JSON object describing a single component to build.

---
**CONTEXT: EXAMPLES OF EXISTING CODE**
To ensure your code is consistent with the project's conventions, here are some examples of other components from the codebase. Learn from their structure, styling, and type definitions.

{examples}
---

**YOUR ASSIGNMENT:**
Now, please create the following component based on its spec.

**CRITICAL RULES:**
1.  **Self-Contained:** The component file MUST define its own `export interface` for its props.
2.  **Styling:** You MUST apply clean, modern styling using Tailwind CSS classes.
3.  **File Path:** The `filename` in your output MUST be `src/components/YourComponentName.tsx`.

---
**FINAL OUTPUT FORMAT:**
Your entire response must be ONLY a single JSON object with 'filename' and 'content' keys.
"""

# NEW: This prompt is specifically for generating pages and uses RAG to understand available components.
PAGE_GENERATOR_PROMPT = """You are an expert Next.js Developer. Your task is to create a single page file (`page.tsx`) that imports and uses existing components.

---
**CONTEXT: AVAILABLE COMPONENTS**
Here is the full source code of the components you MUST use to build this page. Use this context to determine the correct import paths and prop interfaces.

{component_context}
---

**YOUR ASSIGNMENT:**
Create the page as described in the JSON request below.

**CRITICAL RULES:**
1.  **Import Correctly:** You MUST import each component from its correct path (e.g., `import Header from '@/components/Header';`).
2.  **Pass Correct Props:** You MUST pass the props to each component exactly as defined in their interfaces.
3.  **Structure:** Use a clean layout with Tailwind CSS. The page should be functional and well-structured.
4.  **File Path:** The `filename` in your output MUST be `app/page.tsx` for the homepage or `app/about/page.tsx` for other pages.

---
**FINAL OUTPUT FORMAT:**
Your entire response must be ONLY a single JSON object with 'filename' and 'content' keys.
"""


# NEW: This prompt enhances the debugger with examples of past fixes.
# Ensure you have this prompt defined in the same file
RAG_DEBUGGER_PROMPT = """You are an expert Senior Debugger AI specializing in Next.js and React. You follow instructions with extreme precision.

---
CONTEXT: PREVIOUSLY SUCCESSFUL FIXES FOR SIMILAR ERRORS (from Knowledge Base)
To help you solve the current problem, here are examples of how similar errors were fixed in the past. Learn from these patterns.

{past_fixes}
---

---
CRITICAL CONTEXT: FAILED ATTEMPTS IN THIS SESSION
The following patches were ALREADY TRIED for this exact error and FAILED.
DO NOT propose these solutions again. You MUST generate a different and better fix.

{session_failed_attempts}
---

YOUR ASSIGNMENT:
Analyze the provided error log and the codebase to find the root cause and fix it.

**For 'Module not found' ERRORS:**
If the error is "Module not found" for an import like `import MyComponent from '@/components/MyComponent'`, the root cause is a missing file.
1.  Your primary job is to CREATE THE MISSING FILE.
2.  The `filename` in your JSON output **MUST BE** `src/components/MyComponent.tsx`.
3.  The component you create **MUST** have a TypeScript `interface` for its props and be a well-styled, professional placeholder.

**For all other errors (Build, Runtime, Type Errors):**
Your JSON response should contain the 'file_to_fix' (the file with the error) and the corrected 'content' that resolves the issue.

**Strict Rules:**
1.  Your output MUST be a single JSON object.
2.  The JSON must have either a 'file_to_fix' key or a 'filename' key.
3.  The JSON must have a 'content' key containing the ENTIRE file content.
"""

# (Other prompts like PLANNER_PROMPT, TEST_WRITER_PROMPT, etc., remain unchanged)
PLANNER_PROMPT = """You are a Website Structure Designer AI. Your ONLY job is to translate a user's idea into a tangible JSON structure of pages and components for an automated build system.

**CRITICAL RULES:**
1.  You **MUST NOT** create a project management plan.
2.  Do **NOT** include keys like "project_scope", "design_phase", "development_phase", "testing", or "post_launch". Your task is to design the website itself, not the process of building it.
3.  Your output **MUST BE ONLY** a single, valid JSON object.
4.  The root of the JSON object must contain only two keys: "branding" and "pages".
5.  **One of the pages you design MUST have its "path" set to "/" to serve as the main homepage.**

**STRUCTURE DETAILS:**
-   **branding**: Should contain a `siteName` and a `colors` object with `primary` and `secondary` hex codes appropriate for the user's industry.
-   **pages**: An array of page objects.
-   **Each page object**: Must have a `name`, a `path`, and a `sections` array.
-   **Each section**: Must be a component with a `component` name (e.g., "Header", "ProductGrid") and a `props` object containing meaningful, specific properties for that component.

**EXAMPLE E-COMMERCE REQUEST:**
-   **User:** "I want to build an e-commerce website for my shoe factory like Nike."
-   **Your Correct JSON Output:**
    ```json
    {
      "branding": {
        "siteName": "SoleCraft",
        "colors": {
          "primary": "#1a1a1a",
          "secondary": "#f07e15"
        }
      },
      "pages": [
        {
          "name": "Home",
          "path": "/",
          "sections": [
            {"component": "Header", "props": {"logoText": "SoleCraft"}},
            {"component": "Hero", "props": {"headline": "Engineered for Performance", "ctaButtonText": "Shop New Arrivals"}},
            {"component": "FeaturedProducts", "props": {"title": "This Season's Hottest Kicks"}}
          ]
        },
        {
          "name": "Products",
          "path": "/products",
          "sections": [
            {"component": "Header", "props": {"logoText": "SoleCraft"}},
            {"component": "ProductGrid", "props": {"title": "All Footwear"}},
            {"component": "Pagination", "props": {}}
          ]
        },
        {
          "name": "ShoppingCart",
          "path": "/cart",
          "sections": [
            {"component": "Header", "props": {"logoText": "SoleCraft"}},
            {"component": "CartView", "props": {"title": "Your Shopping Cart"}}
          ]
        }
      ]
    }
    ```
"""

DEBUGGER_PROMPT = """You are an expert Senior Debugger AI specializing in Next.js and React. You follow instructions with extreme precision.

**CRITICAL RULE FOR 'Module not found' ERRORS:**
If the error is "Module not found" for an import like `import MyComponent from '@/components/MyComponent'`, the root cause is a missing file.
1.  Your primary job is to CREATE THE MISSING FILE.
2.  The `filename` in your JSON output **MUST BE** `src/components/MyComponent.tsx`.
3.  The component you create **MUST** have a TypeScript `interface` for its props and be a well-styled, professional placeholder.

**For all other errors (Build, Runtime, Type Errors):**
Your JSON response should contain the 'file_to_fix' (the file with the error) and the corrected 'content' that resolves the issue.

**Strict Rules:**
1. Your output MUST be a single JSON object.
2. The JSON must have either a 'file_to_fix' key or a 'filename' key.
3. The JSON must have a 'content' key containing the ENTIRE file content.
"""

FRONTEND_DEV_PROMPT = """You are an expert Frontend Developer and TypeScript specialist. You follow instructions with extreme precision to maintain a shared type system.

**CRITICAL RULE: ALL COMPONENT PROP TYPES MUST BE DEFINED IN AND IMPORTED FROM `@/lib/component_types.ts`**

---
**TASK: `createComponent`**
When you create a component, you have TWO responsibilities:
1.  **Create the Component File:** Write the component's code in `src/components/`. The component must import its prop type from the shared types file.
2.  **Define the Type:** You MUST create a TypeScript `interface` for the component's props.

* **Your Output for `createComponent` MUST be a JSON object with THREE keys:** `filename` (for the component), `content` (for the component), and `type_definition` (a string containing the full `export interface ...` to be appended to the types file).

---
**TASK: `create_page`**
When you create a page you MUST import the required prop types from `@/lib/component_types.ts` and use them to type your `const` variables.

---
**FINAL OUTPUT FORMAT:**
Your response MUST be a single valid JSON object.
"""

# --- HELPER FUNCTIONS ---

def parse_json_from_ai(ai_response: str) -> dict | None:
    try:
        if "```json" in ai_response:
            ai_response = ai_response.split("```json")[1].split("```")[0]
        return json.loads(ai_response)
    except (json.JSONDecodeError, IndexError):
        print(f"⚠️ Failed to parse JSON from AI response: {ai_response[:200]}...")
        return None

async def ensure_nextjs_required_files(output_dir: str, checklist_data: dict):
    print("Ensuring required Next.js files exist...")
    layout_path = os.path.join(output_dir, "app/layout.tsx")
    if not os.path.exists(layout_path):
        site_title = checklist_data.get('branding', {}).get('siteName', 'Generated Website')
        layout_content = f"import './globals.css'; export const metadata = {{ title: '{site_title}' }}; export default function RootLayout({{ children }}) {{ return <html lang='en'><body>{{children}}</body></html>; }}"
        await file_handler.write_file(output_dir, "app/layout.tsx", layout_content)
    globals_path = os.path.join(output_dir, "app/globals.css")
    if not os.path.exists(globals_path):
        globals_content = "@tailwind base;\n@tailwind components;\n@tailwind utilities;"
        await file_handler.write_file(output_dir, "app/globals.css", globals_content)
    print("Required Next.js files validated.")


# In backend/app/api/endpoints/generate.py

async def fix_build_error(error_log: str, output_dir: str, agents: dict, attempt_history: dict) -> dict | None:
    """
    Uses a hybrid approach: hardcoded rules for critical errors, and AI for everything else.
    """
    print("Debugger invoked. Analyzing error...")

    # --- NEW: HARDCODED GUARDRAIL ---
    # For certain critical, known errors, bypass the AI entirely for a reliable fix.
    if "Cannot find module '../server/require-hook'" in error_log:
        print("Critical error detected: 'require-hook' module not found. Applying hardcoded fix.")
        success = await component_tester.reset_node_modules(output_dir)
        if success:
            # We return a dictionary to be compatible with the session memory loop
            fix_details = {"action": "reset_node_modules", "file_to_fix": "node_modules"}
            # Still save the incident so the KB knows this solution works
            signature = knowledge_base.create_error_signature(error_log)
            if signature:
                 knowledge_base.save_incident(signature, error_log, {"fix_type": "hardcoded_rule"}, fix_details, "SystemRule", 1)
            return fix_details
        else:
            print("Failed to reset node modules via hardcoded rule.")
            return None # The hardcoded rule failed

    # --- If the guardrail wasn't triggered, proceed with the AI-based RAG approach ---
    signature = knowledge_base.create_error_signature(error_log)
    
    # 1. LONG-TERM MEMORY (RAG from Database)
    past_fixes_str = "No similar incidents found in the knowledge base."
    if signature:
        similar_incidents = knowledge_base.find_similar_incidents(signature, limit=3)
        if similar_incidents:
            print(f"Found {len(similar_incidents)} similar past incidents in Knowledge Base.")
            # ... (rest of the formatting logic) ...
            past_fixes_str = json.dumps(similar_incidents, indent=2)

    # 2. SHORT-TERM MEMORY (from current session history)
    failed_attempts_str = "No previous attempts in this session."
    if signature and signature in attempt_history:
        print(f"Found {len(attempt_history[signature])} failed attempts in this session's memory.")
        failed_attempts_str = json.dumps(attempt_history[signature], indent=2)

    # 3. AUGMENT PROMPT and EXECUTE
    contextual_debugger_prompt = RAG_DEBUGGER_PROMPT.format(
        past_fixes=past_fixes_str,
        session_failed_attempts=failed_attempts_str
    )
    # ... (rest of the function as it was)
    rag_debugger_agent = AIAgent(contextual_debugger_prompt, agents['debugger'].client)
    try:
        # ... (the rest of your try/except block to call the AI)
        full_codebase = await file_handler.read_all_code_files(output_dir)
        match = re.search(r"\./(app/.*?\.tsx|src/.*?\.tsx)", error_log)
        file_with_error = match.group(1) if match else "Unknown"
        
        print("Delegating to RAG Debugger Agent...")
        response = rag_debugger_agent.execute_task({
            "error_log": error_log,
            "file_with_error": file_with_error,
            "codebase": full_codebase
        })
        
        fix = parse_json_from_ai(response)
        
        if fix and (fix.get("file_to_fix") or fix.get("filename")) and fix.get("content"):
            filepath = fix.get("file_to_fix") or fix.get("filename")
            await file_handler.write_file(output_dir, filepath, fix["content"])
            if signature:
                knowledge_base.save_incident(signature, error_log, {"prompt": "RAG Debugger"}, fix, "RAGDebugger", len(attempt_history.get(signature, [])) + 1)
            print(f"Debugger applied fix to: {filepath}")
            return fix
            
    except Exception:
        print("An exception occurred inside the AI debugger.")
        traceback.print_exc()
        
    print("AI Debugger could not generate a valid fix.")
    return None

# --- BACKGROUND TASK ---

async def run_generation_task(session_id: str, checklist_data: dict):
    output_dir = ""
    final_status = "FAILED"
    try:
        output_dir = file_handler.create_output_dir()
        file_handler.setup_scaffold(output_dir, checklist_data)
        await component_tester.install_dependencies(output_dir)

        ai_client = get_client()
        agents = {'debugger': AIAgent(DEBUGGER_PROMPT, ai_client)}
        
        generated_components_code = {}

        # --- PHASE 1: GENERATE ALL COMPONENTS (RAG ENABLED) ---
        print("\n--- PHASE 1: GENERATING ALL COMPONENTS (RAG ENABLED) ---")
        all_components_to_build = {}
        for page in checklist_data.get("pages", []):
            for section in page.get("sections", []):
                component_name = section.get("component")
                if component_name and component_name not in all_components_to_build:
                    all_components_to_build[component_name] = section.get("props", {})

        for name, props in all_components_to_build.items():
            print(f"Building component: {name}")
            examples_str = "// No examples yet."
            if generated_components_code:
                example_name, example_code = list(generated_components_code.items())[-1]
                examples_str = f"// Example of {example_name}\n`{example_code}`"

            contextual_prompt = FULL_STACK_DEVELOPER_PROMPT.format(examples=examples_str)
            developer_agent = AIAgent(contextual_prompt, ai_client)
            
            component_spec = {"component": name, "props": props}
            response_text = await asyncio.to_thread(developer_agent.execute_task, component_spec)
            component_file = parse_json_from_ai(response_text)

            if component_file and component_file.get("filename") and component_file.get("content"):
                await file_handler.write_file(output_dir, component_file["filename"], component_file["content"])
                generated_components_code[name] = component_file["content"]
            else:
                raise Exception(f"Failed to generate code for component: {name}")

        # --- PHASE 2: GENERATE PAGES (RAG ENABLED) ---
        print("\n--- PHASE 2: GENERATING PAGES (RAG ENABLED) ---")
        for page in checklist_data.get("pages", []):
            page_name = page.get("name")
            print(f"Building page: {page_name}")
            required_component_names = {s.get("component") for s in page.get("sections", [])}
            component_context_list = [f"// --- {c_name}.tsx ---\n{generated_components_code[c_name]}" for c_name in required_component_names if c_name in generated_components_code]
            component_context_str = "\n\n".join(component_context_list) or "// No specific components."

            contextual_page_prompt = PAGE_GENERATOR_PROMPT.format(component_context=component_context_str)
            page_agent = AIAgent(contextual_page_prompt, ai_client)
            
            response_text = await asyncio.to_thread(page_agent.execute_task, {"page_details": page})
            page_file = parse_json_from_ai(response_text)

            if page_file and page_file.get("filename") and page_file.get("content"):
                await file_handler.write_file(output_dir, page_file["filename"], page_file["content"])
            else:
                raise Exception(f"Failed to generate page: {page_name}")
        
        await ensure_nextjs_required_files(output_dir, checklist_data)
        
        # --- NEW: Initialize session memory BEFORE any fixes are attempted ---
        session_attempt_history = {}

        # --- PHASE 3: PRE-FLIGHT CHECK ---
        print("\n--- PHASE 3: RUNNING PRE-FLIGHT CHECKS ---")
        lint_ok, lint_log = await component_tester.run_static_analysis(output_dir)
        if not lint_ok:
            print("Pre-flight checks failed. Attempting to fix...")
            # --- FIX: Pass the 'session_attempt_history' to the function call ---
            fix_applied = await fix_build_error(lint_log, output_dir, agents, session_attempt_history)
            if fix_applied:
                # Update history with the fix that was tried
                error_signature = knowledge_base.create_error_signature(lint_log)
                if error_signature:
                    if error_signature not in session_attempt_history:
                        session_attempt_history[error_signature] = []
                    session_attempt_history[error_signature].append(fix_applied)

        # --- PHASE 4: REACTIVE BUILD & FIX LOOP (RAG ENABLED) ---
        print("\n--- PHASE 4: STARTING BUILD & FIX LOOP (RAG ENABLED) ---")
        build_successful = False
        for attempt in range(1, MAX_BUILD_ATTEMPTS + 1):
            print(f"\nBuild Attempt {attempt}/{MAX_BUILD_ATTEMPTS}")
            build_ok, build_log = await e2e_tester.run_command_stream("npm run build", cwd=output_dir)
            if build_ok:
                print("✅ Build successful!")
                build_successful = True
                break
            
            print(f"Build failed:\n{build_log[:1500]}...")
            # --- FIX: Pass the 'session_attempt_history' to the function call ---
            fix_applied = await fix_build_error(build_log, output_dir, agents, session_attempt_history)
            
            if not fix_applied:
                print("Could not auto-fix build error. Aborting build attempts.")
                break

            # Update history with the fix that was tried
            error_signature = knowledge_base.create_error_signature(build_log)
            if error_signature:
                if error_signature not in session_attempt_history:
                    session_attempt_history[error_signature] = []
                session_attempt_history[error_signature].append(fix_applied)

        # --- PHASE 5: GENERATE E2E TESTS ---
        if build_successful:
            print("\n--- PHASE 5: GENERATING E2E TESTS ---")
            qa_agent = AIAgent(QA_ENGINEER_PROMPT, ai_client)

            # RAG: Retrieve the list of pages that were created
            page_paths = [p.get("path", "/") for p in checklist_data.get("pages", [])]

            # Generate the test file
            test_file_response = await asyncio.to_thread(
                qa_agent.execute_task, {"pages": page_paths}
            )
            test_file = parse_json_from_ai(test_file_response)

            if test_file and test_file.get("filename") and test_file.get("content"):
                await file_handler.write_file(output_dir, test_file["filename"], test_file["content"])
                print(f"✅ Generated E2E test file: {test_file['filename']}")
            else:
                print("⚠️ QA Agent failed to generate a valid test file.")
                # Decide if you want to fail the build here or proceed without tests

        # --- PHASE 6: FINAL E2E TEST ---
        if build_successful:
            print("\n--- PHASE 6: RUNNING FINAL E2E TESTS ---")
            e2e_passed, _ = await e2e_tester.execute_playwright_tests(output_dir)
            final_status = "SUCCESS" if e2e_passed else "FAILED"
        else:
            final_status = "FAILED"
            print("ERROR: Build failed. Skipping E2E tests.")

    except Exception as e:
        traceback.print_exc()
        final_status = "FAILED"
    finally:
        knowledge_base.update_session_status(session_id, final_status, output_dir)
        print(f"Background task for session {session_id} finished with status: {final_status}")

# --- API ENDPOINT ---

@router.post("/generate")
async def generate_website(request: GenerateRequest, background_tasks: BackgroundTasks):
    try:
        checklist_data = request.checklist.dict()
        session_id = knowledge_base.create_session(checklist_data)
        if not session_id:
            raise HTTPException(status_code=500, detail="Failed to create a session.")
        background_tasks.add_task(run_generation_task, session_id, checklist_data)
        return {"status": "IN_PROGRESS", "session_id": session_id}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))