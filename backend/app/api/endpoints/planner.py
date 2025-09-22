
import traceback
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.agents.base_agent import AIAgent
from app.agents.ai_clients import get_client
from app.api.endpoints.generate import PLANNER_PROMPT, parse_json_from_ai
from app.services import knowledge_base


router = APIRouter()

class PlannerRequest(BaseModel):
    """Defines the expected request body for the planner endpoint."""
    prompt: str

@router.post("/create-checklist")
async def create_checklist(request: PlannerRequest):
    """
    This endpoint receives a natural language prompt from the user,
    delegates it to an AI Planner Agent, and returns a structured JSON checklist.
    """
    try:
        print("🤖 Planner endpoint called. Getting AI client...")
        ai_client = get_client()
        
        print("🤖 Initializing Planner Agent...")
        planner_agent = AIAgent(system_prompt=PLANNER_PROMPT, client=ai_client)
        
        print(f"🤖 Delegating user prompt to Planner Agent: '{request.prompt[:50]}...'")
        response_text = planner_agent.execute_task(
            {"user_request": request.prompt}
        )
        
        print("🤖 AI Planner responded. Parsing JSON checklist...")
        checklist_json = parse_json_from_ai(response_text)
        
        if not checklist_json:
            print("❌ Failed to parse a valid JSON checklist from AI response.")
            raise HTTPException(
                status_code=400,
                detail="The AI failed to generate a valid checklist from your prompt. Please try rephrasing your request."
            )
            
        print("✅ Successfully generated checklist.")
        return checklist_json

    except Exception as e:
        print(f"❌ An unexpected error occurred in the planner endpoint: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/status/{session_id}")
async def get_status(session_id: str):
    """Polls the database for the status of a generation session."""
    try:
        status = knowledge_base.get_session_status(session_id)
        if not status:
            raise HTTPException(status_code=404, detail="Session not found.")
        return status
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))