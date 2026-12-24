import json 
import os
from dotenv import load_dotenv
from groq import Groq
from pydantic import BaseModel,Field 

load_dotenv()
GROQ_MODEL ="openai/gpt-oss-20b" 

class EmailDraft(BaseModel):
    subject:str=Field(default ="Application for Role")
    body:str = Field(default= "")

def fallback_email(job:dict , name:str, skills:str, background:str)-> dict:
    title=job.get("title","the open position")
    company =job.get("company","your team")
    subject = f"Application for {title} - {name}"
    body =(
        f"Dear {company} Hiring Team \n\n"
        f"I am writing to express my interest in the title{title} role at {company}."
        f"{background}\n\n"
        f"My relevant skills include {skills}, which align well with  what you are looking for ."
        f"I would welcome the opportunity to discuss how I can contribute to your team .\n\n"
        f"Best regards , \n{name}"

    )
    return EmailDraft(subject = subject,body=body).model_dump()

def generate_application_email(job:dict, name:str,skills:str,background :str)-> dict:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return fallback_email(job,name,skills,background)

    try:
        client =Groq(api_key=api_key)

        prompt=("Write a concise,professional job application email as a JSON object"
                "with exact keys: subject,body.\n"
                "Rules:\n"
                "- Keep the body under 150 words.\n"
                "- Only mention skills and background provided by the applicant. Never invent experience.\n\n"
                f"Job Title:{job.get('title')}\n"
                f"Company: {job.get('company')}"
                f"Job Skills: {job.get('skills')}\n"
                f"Applicant Name: {name}\n"
                f"Applicant Skills: {skills}\n"
                f"Applicant Background: {background}"
            )
        response= client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                  {"role":"system","content":"You are a concise career assistant. Return valid JSON only."},
                  {"role":"user","content":prompt},
             ],

            response_format={"type": "json_object"},
            temperature =0.4,

        )

        raw = json.loads(response.choices[0].message.content)
        return EmailDraft (**raw).model_dump()
    except Exception as e :
        print(f"[EmailAssistant] Groq failed ({e}); using fallback.")
        return fallback_email(job,name,skills,background)
    

        