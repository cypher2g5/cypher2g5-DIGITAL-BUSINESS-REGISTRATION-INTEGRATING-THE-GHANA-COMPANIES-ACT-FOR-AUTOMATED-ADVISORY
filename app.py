import os
import streamlit as st

from langchain_community.document_loaders import TextLoader
from langchain_text_splitters import CharacterTextSplitter

from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_community.vectorstores import Chroma

from langchain.chains import RetrievalQA
from langchain_openai import OpenAI


# Django registration system files
PROJECT_FILES = [
    "README.md",
    "portal/settings.py",
    "portal/urls.py",
    "registration/views.py",
    "registration/urls.py",
    "registration/annual_filing.py",
    "registration/business_types.py",
    "registration/change_of_details.py",
    "registration/company_name_match.py",
    "registration/email_service.py",
]


@st.cache_resource(show_spinner=False)
def build_qa_chain():

    documents = []

    for file_path in PROJECT_FILES:

        if os.path.exists(file_path):

            loader = TextLoader(
                file_path,
                encoding="utf-8"
            )

            documents.extend(loader.load())


    if not documents:
        raise FileNotFoundError(
            "No registration system files were found."
        )


    # Split documents into chunks
    text_splitter = CharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=100
    )

    docs = text_splitter.split_documents(documents)


    # Free HuggingFace embeddings
    embeddings = HuggingFaceEmbeddings(
        model_name="sentence-transformers/all-MiniLM-L6-v2"
    )


    # Store in Chroma database
    db = Chroma.from_documents(
        docs,
        embeddings
    )


    retriever = db.as_retriever(
        search_kwargs={
            "k": 4
        }
    )


    # Optional OpenAI answer generation
    if os.getenv("OPENAI_API_KEY"):

        llm = OpenAI(
            temperature=0
        )

        qa = RetrievalQA.from_chain_type(
            llm=llm,
            retriever=retriever
        )

    else:

        qa = retriever


    return qa



def main():

    st.set_page_config(
        page_title="Registration System Assistant",
        page_icon="🤖",
        layout="centered"
    )


    st.title(
        "Registration System Assistant Bot"
    )

    st.caption(
        "AI assistant powered by LangChain, HuggingFace embeddings and Chroma"
    )


    with st.sidebar:

        st.subheader(
            "System Information"
        )

        st.write(
            "Knowledge source:"
        )

        for file in PROJECT_FILES:
            st.write(
                "✓ " + file
            )


    try:

        qa = build_qa_chain()

    except Exception as error:

        st.error(
            str(error)
        )

        return



    question = st.text_input(
        "Ask a question about the registration system:"
    )


    if question:

        with st.spinner(
            "Searching system knowledge..."
        ):

            if os.getenv("OPENAI_API_KEY"):

                answer = qa.run(question)

            else:

                docs = qa.invoke(question)

                answer = "\n\n".join(
                    [
                        doc.page_content
                        for doc in docs
                    ]
                )


        st.success(
            "Answer"
        )

        st.write(
            answer
        )



if __name__ == "__main__":

    main()